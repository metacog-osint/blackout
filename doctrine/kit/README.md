# tic-doctrine

The shared doctrine kit for The Intelligence Company's programs (Noisefloor, Watchfloor, Context, Vigil, PropertyCast,
and the programs still to come). It turns each program's measurements into judgments that can be read the same way,
drawn on one map (COP) and scored (Verdict).

**What is in it**

| Path | What |
|---|---|
| `vocab/` | Reference vocabularies: ICD 203 likelihood with UK and Kent crosswalks; the confidence rubric; contract enums; JP 3-04 information aspects, PMESII-PT, ASCOPE, the competition continuum; CISA's 55 National Critical Functions with a published sector and lifeline crosswalk; FEMA's eight lifelines and status colours; response ladders (PAGER, USGS volcano alert levels, GDACS, Copernicus EMS, IFRC, EASA, State Department); Admiralty grades; ICD 203's nine tradecraft standards; actor roles and types, and source owners, for characterising entities and sides without friend-or-foe labels; the suite's shared zone keys (`zones.json`, Watchfloor's) |
| `schema/` | Feed contract v2 as JSON Schema |
| `geo/` | Country outlines and label points, US state outlines, and the sea gazetteer (`seas.json`, Natural Earth's named marine areas, public domain) |
| `python/tic_doctrine/` | Likelihood, confidence, contract checks, the tradecraft linter, register checks, source health, withholding counts, tips between programs, the history log, Atom and JSON feeds (standard library only) |
| `js/tic-doctrine.js` | The same likelihood, confidence, lifeline, ladder and tip-matching logic for web pages (ES module, no dependencies) |
| `vocab/programs.json` | The suite registry: every program, its feed, its home layer, and the datasets it owns |
| `docs/` | The contract, the reader's language key, the confidence rubric, the sources-and-withholding page, the history log format, the significance method for closures and official warnings (draft), and a method note on what open sources did before major crises, a replay with controls ([`docs/crisis-leadup-replay.md`](docs/crisis-leadup-replay.md)), and a worked example that reads one event, Bahrain on 15 November 2026, against what the sites showed and missed ([`docs/worked-example-bahrain-2026-11-15.md`](docs/worked-example-bahrain-2026-11-15.md)) |
| `corrections/` | The suite's corrections log (`tic-correction/1`, append-only); `tools/build_corrections.py` writes it to [`docs/corrections.md`](docs/corrections.md). [`docs/standards.md`](docs/standards.md) is the versioned front page of the analytic standards, and [`docs/oovs-mapping.md`](docs/oovs-mapping.md) maps them to the OWASP OSINT Verification Standard |
| `cards/` | A method card per live program (`tic-method-card/1`): what it measures, the judgments it makes, its baseline, its known failure modes and what it shows when a source fails. `tools/build_cards.py` writes them, with each program's licence from the registry, to [`docs/method-cards.md`](docs/method-cards.md) |
| `templates/doctrine/` | A program's registers: requirements, indicators and warning problems, assumptions, function map, sources, method |
| `tools/` | `sync.py` copies the kit into a program as `doctrine/kit/`; `build_js.py` and `build_schema.py` regenerate from `vocab/`; `lint_live.py` lints every program's live feed with this kit; `link_preview.py` gives a site its link preview, canonical links, `robots.txt` and sitemap ([`docs/link-previews.md`](docs/link-previews.md)) |

**Use in a program**

```
python tools/sync.py ../<program>                # vendor the kit into <program>/doctrine/kit/
python doctrine/kit/tic.py lint <feed>.geojson --doctrine doctrine
python doctrine/kit/tic.py registers doctrine
python doctrine/kit/tic.py health doctrine/sources.json --out doctrine/health.json
python doctrine/kit/tic.py history site/data/feed.geojson --dir history --ended site/data/ended.geojson
```

**Privacy guard in a program.** The guard is a reusable workflow. It fails a pull request, or a push to `main`, that
adds a local path, a machine name or a private file name. Save this as `.github/workflows/privacy-guard.yml` in the
program, with its own default branch in `branches`. Its check appears on a pull request as `guard / guard`.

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

**Tips between programs (0.4.0, 1 Nov 2026).** Each dataset is collected once, by the program that owns it
(`vocab/programs.json`); the others read the owner's findings instead of collecting them again. A program lists what it
wants in `doctrine/interests.json` (areas as country sets, then interests: which programs, tiers, response stages,
title words or measure tests). `tips()` matches those interests against the bus, COP's merged snapshot of every live
feed, or against one feed; `cite()` turns a tip into a source entry that carries the upstream lineage, so the
two-source rule and convergence count each original source once; `diff()` finds new, changed and ended tips between
runs. A stale producer gives stale tips, drawn grey.

**Geometry (0.4.1).** Items placed only by shape, such as navigational warnings at sea, match an area through the
countries their points fall in, or through `boxes` in `interests.json` (`[west, south, east, north]` per area, one box
or a list). Matching uses bounding boxes, so a very large warning area can land in two neighbouring areas, and boxes do
not cross the 180° meridian. A registry entry stays `planned` (with a `status_note`) until its program publishes real
data at its address. Vis went live on 8 Nov 2026 (0.4.2), Blackout on 12 Nov 2026 (0.4.3); 0.4.4 (13 Nov 2026) adds Blackout's Cloudflare Radar data and its eleven provider status feeds to its entry. 0.4.5 (13 Nov 2026) adds Blackout's routing, power and context lanes (Radar BGP, the IAEA's Zaporizhzhya updates, ODIN, EIA-930, NASA Black Marble, Access Now STOP, Citizen Lab test lists) to its `owns`, and each new source's licence, as Blackout's `doctrine/sources.json` states it, to its `terms`. Headwind went live on 13 Nov 2026 (0.4.6): its `terms` are its feed's own licence line and its `owns` lists what it collects today. 0.4.7 (13 Nov 2026) adds Blackout's base rates for US state outages from ORNL's EAGLE-I outage history to its `owns`, and that history's licence (CC BY 4.0, as its figshare record states) to its `terms`. Orbit went live on 13 Nov 2026 (0.4.8), the same way: launches, scheduled launches, reentries and catalog changes from GCAT and Launch Library 2. Launch went live on 14 Nov 2026 (0.4.9): FAA space-operations TFRs and the scheduled launches that coincide with a closure area, beside its launch and reentry closure history.

```
python doctrine/kit/tic.py tips doctrine                  # against the bus
python doctrine/kit/tic.py tips doctrine --feed <url>     # against one program's feed
```

**History (0.5.0, 14 Nov 2026).** A feed carries what is active now; `history` keeps what was. Each run compares the
feed just built with the last run and logs one line per item that is new, changed (tier or response stage) or ended,
with the full item, to `history/log/YYYY/MM/DD.jsonl` (format `tic-history/1`, first written for Elements). An item
ends only when its source was read well on that run. The program serves the last 7 days of ended items beside its
feed as `data/ended.geojson`. Format and adoption steps: `docs/history-log.md`. 0.5.1 (14 Nov 2026): a health entry's own
`state`, when it gives one, must be fresh, late or up for its items to end (Cordon withholds a stale source's items).
0.5.2 (14 Nov 2026): Headwind's entry adds the EU and UK sanctions lists to its `owns`, and their licences and USGS's
(CC0 1.0) to its `terms`.
0.5.3 (14 Nov 2026): Undertow is live (influence operations, family Information, prefix `UT-WP`), with its
events and STIX files in `extra`.
0.5.4 (15 Nov 2026): Wake's entry, still planned, describes its rebuilt PortWatch lane: status note, terms, `owns`,
and freshness windows of 240 and 408 hours on its items' `data_as_of`, because PortWatch publishes weekly with a
lag of 2 to 9 days (Wake's own source health: fresh to 10 days, late to 17).
0.5.5 (15 Nov 2026): Wake is live (vessel transits through 28 chokepoints, family Maritime, prefix `WK-WP`) at wake.theintelligence.company,
read and deployed by hand once a week until the IMF permits automated pulls.
0.5.6 (15 Nov 2026): optional `data_as_of_precision` (`day` or `month`) for sources that give no time, with the
linter's midnight-UTC check and `asOfDateLabel()` in the browser module, so a date-only item is shown as a date and
not as the evening before; Undertow's `terms` now say what it quotes with credit (Meta, OpenAI, TikTok, EEAS).
0.5.7 (15 Nov 2026): optional item field `subdivisions` (ISO 3166-2 codes such as `US-HI`, each one's country also
in `countries`), so a consumer can tell a notice in Hawaii from one for all of the United States (15 Nov 2026);
`geo.subdivision_at(lat, lon)` and `geo.subdivisions_for_geometry(geom)` name the US state from Natural Earth's 1:10m
outlines (`geo/subdivisions.json`, built by `tools/build_subdivisions.py`; right to about 1 km at a state line).
0.5.8 (15 Nov 2026): the registry names Launch's history source as Launch's charted notices, not a person.
0.5.9 (16 Nov 2026): Relief is live (humanitarian response: IFRC GO appeals and WHO Disease Outbreak News, family
Society, prefix `RL-WP`) at relief.theintelligence.company; the planned `humanitarian` entry is renamed `relief`.
0.5.10 (16 Nov 2026): Launch's registry row names the history sources it ingests: NotamForChina (Apache-2.0),
Joey0609/notams (MIT), and Internet Archive copies of FAA TFRs and NGA warnings (US Government works), with GCAT.
0.5.11 (17 Nov 2026): Noisefloor's and Orbit's registry rows describe what each runs now: Noisefloor's space weather
(COSMIC-2 limb S4, ground ROTI), satellite-sensor interference lanes and sun outages; Orbit's TIP reentry predictions,
listed orbit changes, GEO region, new-payload paths and Secure World Foundation history, with their sources' terms.
Orbit's launch lines stay until Launch takes the schedule and ledger.
0.5.12 (18 Nov 2026): Blackout's registry row names its newest lanes: US ground stops from the FAA's ATCSCC, GitHub's
status feed, and outages the public and the press report (Bluesky post counts, GDELT headline counts), with each
source's terms word for word from Blackout's source register.
0.5.13 (18 Nov 2026): `history --reading-key PROPERTY` (opt-in): a move of that property is a `changed` line too,
with its value before in `was`, so a program whose ids stay the same across readings of a series (Headwind, with
`data_as_of`) logs every reading without reporting the one before as ended. Programs that do not pass it see no
change.

**0.6.0 (18 Nov 2026): feed contract revision 2.1.** Step 2 of the feed-contract migration (the suite's decisions D1 to D8,
18 Nov 2026). Additive: the contract string stays `tic-feed/2`, every new field is optional, and every feed that
passed 0.5.12 passes 0.6.0 with the same errors (checked on the 16 feeds in the registry, COP's among them, read
live on 18 Nov 2026).
- New optional item fields: `last_change`, `last_change_at`, `event_start`, `event_end`, `event_time_precision`,
  `subject_id`, `signal`, `sea_areas`, `place_basis`, `baseline_ref.flag_rate`, `sources[].lane`. Header:
  `contract_rev` (`"2.1"`), `kit`, and a documented `health` member (one key set; states fresh, late, stale, failing,
  never, up). Tightened meanings of `data_as_of`, `countries` (by overlap) and tier `anomaly` (D5: own history, 5%
  flag-rate cap, 72-hour hold). Vocabulary in `vocab/enums.json` 1.1; schema rebuilt, with the header under `$defs`.
- The linter checks each new field's shape when present (an error) and counts its absence per feed (a warning,
  never a failed build), and ends with a coverage line per field. A feed that states `contract_rev: "2.1"` is held to
  the health shape and the tightened `data_as_of` as errors; otherwise they are warnings.
- `geo.countries_overlapping()` (countries by overlap) beside the vertex-based `countries_for_geometry()`;
  `geo.sea_areas_for_geometry()`, `sea_at()`, `sea_name()` and `sea_slugs()` on the new gazetteer `geo/seas.json`:
  291 named areas from Natural Earth 1:10m marine areas, release v5.1.2 (public domain), built by
  `tools/build_seas.py`. Natural Earth has no separate Strait of Hormuz and no canals.
- History keys on `subject_id` when present, on `id` otherwise; lines carry `subject_id`; the state records `since`
  and when each subject last moved. `history --fill-last-change` (and `fill_last_change()`) fills `last_change` from
  the log for programs with no better knowledge.
- `contract.event_interval()` and the browser module's `eventInterval()` give an item's exact event interval;
  `seaName()` names a sea area; `health.feed_health()` turns a source-health report into header entries.
- New worked example `tests/fixtures/good-2.1.geojson`: the four example items with every 2.1 field.

**0.6.1 (18 Nov 2026): the shared zone list (D4).** `vocab/zones.json`: Watchfloor's 16 zone keys with names, ISO
countries and map points, and its one retired key (`17_Horn_of_Africa`, into `18_Ethiopia_Eritrea` and
`19_Somalia`), built by `tools/build_zones.py` from Watchfloor's `catalog/entities.json` (catalog 2026-10-27.1,
more-context `6bedddb`) and checked against Watchfloor's live feed. A `subject_id` of kind `zone` naming a key not in
the list, or a retired one, is a warning. `vocab.zones()`, `retired_zones()`, `zone()`; JS `zoneName()`. No feed
sends zone subjects yet, so no feed's lint changes.

**0.6.2 (18 Nov 2026): corroboration (D11) and four fixes from the 15 Nov kit review.** Additive: no feed's lint
gains an error (checked on the 16 registry feeds as read on 18 Nov 2026).
- **`corroboration` (D11):** an optional member for event items, "reported, then corroborated". The linter checks its
  shape and rules when present, and coverage counts it. The vocabulary is `corroboration_state` and
  `corroboration_basis` in `vocab/enums.json` 1.2.
- **M1, language key:** the kit repo is public, so `language_key` should be its page
  (`contract.LANGUAGE_KEY_URL`). A vendored copy draws a warning. Five feeds point at copies today: Context, COP,
  Noisefloor, Vigil and Watchfloor.
- **M4, Admiralty credibility 1:** a grade of 1 on an item with one independence group draws a warning, "grade it 2
  at most". Today that is 959 items on Cordon, 195 on Elements and 105 on Headwind.
- **M5, linter labels:** each row now reads "the fields it needs". The header says the check is structural, and
  standards 4, 7 and 8 print `n/a` when the files hold no judgments, updates or forecasts to check.
- **G3, confidence:** `confidence.method_scored(scores, program)` reads Verdict's `scores.json`, so a program with a
  scored record (Verdict's `skill_min_n`, 30) can reach High. No program has one yet.
- The fixtures link the public key; the 2.1 example's KEV item is graded A2 and corroborated by its issuer, and the
  strike is a reported party claim.

**0.6.4 (19 Nov 2026): code licences in the program register.** `vocab/programs.json` `terms` now say "code GNU
AGPL-3.0" for Blackout, Cordon, Elements, Headwind and Relief, which are AGPL-3.0 since 19 Nov 2026 (they read "code
MIT"). Blackout's feed takes its licence line from here, so it changes at Blackout's next kit sync. No code change.

**0.6.3 (18 Nov 2026): `history` takes the feed's own time.** Without `--now`, the run's time is the feed's
`generated_at` (the wall clock when the feed has none, or when it is later than the clock), so `first_seen` and a
filled `last_change_at` are never later than the items' `published_at`. Before, the step ran seconds after the build
and stamped the wall clock, and the contract check "last_change_at is later than published_at" failed: it stopped
every Blackout deploy on 18 Nov 2026 from 22:14 UTC until Blackout passed `--now` (PR #8). `--now` still wins.
`history.run_time(feed)`.

**0.6.4 (18 Nov 2026): Orbit's registry row names the GEO page.** `owns` adds the GEO page (globe, rendezvous and
proximity pairs, callouts and the belt board), which moved from Noisefloor on 18 Nov 2026; Noisefloor's row already
named no GEO lane. Registry text only.

**0.6.5 (21 Nov 2026): Blackout's registry row names NetBlocks and the trend series.** `owns` adds NetBlocks' reports
(from its public Bluesky posts: times, links, parsed fields and short excerpts) and the daily outage series per country
(IODA, Cloudflare Radar and NetBlocks, for 7, 14 and 30-day trends). `terms` adds NetBlocks' terms word for word from
Blackout's doctrine/sources.json: NetBlocks publishes no reuse licence (all rights reserved), so Blackout never
republishes a post's full text. Registry text only.

**0.6.6 (21 Nov 2026): Blackout's registry row names internet-user exposure.** `owns` adds internet users per
country (ITU's share of people online times the population, via the World Bank's WDI) as an upper bound on exposure
beside each country outage and in the trend series, never users affected. `terms` adds the ITU/World Bank terms word for
word from Blackout's doctrine/sources.json. Registry text only.

**0.6.7 (20 Nov 2026): Blackout's registry row names Viasat MSS.** `owns` adds Viasat MSS to the providers' own
status feeds (Viasat's page for its mobile satellite services, the one satellite operator beyond Starlink found with a
readable feed). `terms` adds its licence word for word from Blackout's doctrine/sources.json. Registry text only.

**0.6.8 (20 Nov 2026): Blackout's registry row names satellite-network traffic drops.** `owns` adds satellite
networks' traffic drops against their own weekday-matched normal (Blackout's BO-IND-21, read from Cloudflare Radar
traffic by network). `terms` already credits Cloudflare Radar data CC BY-NC 4.0. Registry text only.

**0.6.9 (20 Nov 2026): Relief's registry row matches relief-0.3.** `status_note` and `owns` name the HDX HAPI and ReliefWeb lanes (IPC stays planned); `terms` adds the HAPI and ReliefWeb terms. Registry text only.

**0.6.10 (21 Nov 2026): Wake's licence in the program register.** `terms` now says "Wake code GNU AGPL-3.0" (it read "code MIT"), matching Wake's LICENSE. Registry text only.

**0.6.11 (24 Nov 2026): neutral attributions.** Dated notes in the schema, vocabularies, templates, docs and tools no longer name a person: each keeps its date ("(15 Nov 2026)"), and a rule or decision is "the suite's". Wording only; no field, value or rule changes.

**0.6.19 (27 Nov 2026): Relief's terms line names links from the ten-year IFRC GO read.** Relief's public history
keeps an index of the ten-year read (appeal id, record hash and IFRC's link) besides its counts, so `terms` now says
"counts and links only from the ten-year read" (it read "counts only"). The full records stay out of public files.
Registry text only.

**0.6.20 (3 Dec 2026): the history log can record edits.** `history.update(edits=True)` and `tic.py history
--log-edits` (opt-in) write an `edited` line when an open item's content changes and its status does not, with only
the changed fields and the content hashes before and after (`docs/history-log.md`); `history.apply_edit()` applies
one. `valid_until` and `data_as_of` join `published_at` as fields that change on every run, so `updates` counts
content edits, not runs. Without the option a program's log is unchanged.


**0.6.48 (30 Dec 2026): copied alternatives are a warning, and three register rows match the live feeds.** The linter
warns when two or more judgments of a feed list the same alternatives, because alternatives that fit every judgment
explain none of them. It stays a warning, so no build fails on it. In `vocab/programs.json`, the `owns` lists of Cordon,
Elements and Vis named live sources as planned and left others out. They now match what each feed carried on 30 Dec 2026.

**0.6.47 (30 Dec 2026): the linter names the contract revision a feed states.** Its report printed "revision 2.1" for
every feed. It now prints the revision that the feed header states and the latest one, 2.2.

**0.6.46 (30 Dec 2026): Russia's outline no longer carries false borders.** `geo/countries.json` held Russia's mainland
cut into four parts, so a map that draws the outlines showed straight lines at 32.4 E, 44.3 N and 46.3 N. The builder
cut every outline whose bounding box met the Crimea box. It now keeps an outline whole when none of it lies inside the
box, and a test looks for edges along those lines. Country lookups change only within about a kilometre of the outline.
Three other repairs come with it. A feed entry whose item has no visual now opens the item's `link`, or its first
source with an address, instead of the program's home page. The linter lists errors first, up to 20 under each
standard, so warnings no longer hide them. An item that ended and then came back under its `subject_id` no longer
stays in the 7-day ended list while it is open.

**0.6.45 (29 Dec 2026): the guard reads published output.** `python tic.py guard --output site` checks built pages,
feeds and data files, by file or folder, and fails with the file and line when one carries a term kept out of output.
It holds the terms as hashes and never prints one. A path that is not there, or an empty folder, fails as not checked.

**0.6.44 (29 Dec 2026): the privacy guard can allow a term in one repository.** `ALLOWED_IN_REPO` in `guard.py` lists
a term that names the area a product covers, for that product's repository only. Every other repository still blocks it.

**0.6.43 (28 Dec 2026): `tips.cite()` sends only the list of independence groups.** The "+"-joined
`independence_group` string is gone from a cited tip. `ladder.source_group()` and the tip reader use
`independence_groups`, so coverage counts are unchanged. Readers need kit 0.6.40 or later.

**0.6.42 (28 Dec 2026): the privacy guard reads three words in a row and keeps a second list.** `guard` also checks
each run of three neighbouring word pieces. Six more blocked terms, held as hashes like the rest, apply to code,
pages, documents, file names and commit messages, and not to data files, where the same words are ordinary.

**0.6.41 (28 Dec 2026): `country_at` reads enclaves.** The country outlines have no holes, so a point in Lesotho
or Vatican City came back as the country around it. `country_at` now returns the smallest outline that
holds the point. `countries_overlapping` still names both countries for a shape inside an enclave.
Vatican City's outline is now a hand-set approximate box, because Natural Earth's rounded ring missed the city.

**0.6.40 (24 Dec 2026): a tip's independence groups are a list.** `tips.cite()` adds `independence_groups`, the
sorted list of the upstream groups a tip rests on (or the producer program), so a group name with "+" in it stays
whole. The contract and schema accept the list on any source, and `contract.source_groups()` reads either form; the
check of credibility 1 counts the list's groups. `independence_group` still carries the groups joined with "+" for
readers of 0.6.39 and earlier, for one release.

**0.6.39 (22 Dec 2026): Wake's Global Fishing Watch lanes are live.** Wake's `owns` replaces the planned Global
Fishing Watch line with what it now carries: AIS-off events worldwide and the activity of ships broadcasting a
sanctions-listed IMO number (wake-2.11), and vessels present and radar detections at the 28 chokepoints (wake-2.12).
Its terms add Global Fishing Watch's CC BY-NC 4.0 and credit. Wake's method card says the same. Registry text only.

**0.6.38 (16 Dec 2026): the privacy guard reads word pieces.** `guard` also splits words at "-", "_", "~" and other
punctuation and checks each piece and each pair of neighbouring pieces, so a blocked term joined to another word is
still found. Two more blocked terms, held as hashes like the rest.

**0.6.37 (10 Dec 2026): chart downloads and embeds for web pages.** `js/tic-doctrine.js` adds `chartCsv` (the chart's numbers as CSV, with spreadsheet-formula guarding), `chartSvg` (a standalone SVG file with scripts and handlers stripped), `addChartDownloads` (two buttons after a chart) and `embedSnippet` (an https-only iframe for a page or card). The kit's own code, written to the common pattern of a download button per chart; nothing is copied from another site's chart library.

**0.6.36 (10 Dec 2026): feeds a reader can subscribe to.** `feeds.py` and `tic.py feeds` write Atom 1.0 and
JSON Feed 1.1 files from a program's tic-feed/2 feed: one pair for every item, one per `--view` (the items whose
property or id part has one of the listed values) and one per value of each `--by` group (per region, zone or kind),
with an `index.json` (`tic-feeds/1`) listing every file. One entry per item and status (tier and response_stage,
plus any `--status-key`), so an item's appearance and each move of its level are entries and an edit is not; nothing
is kept between runs. Judgments are quoted as the item states them. `feeds.alternate_links()` gives a page's
`<link rel="alternate">` tags, `feeds.subscribe_html()` a list for a Subscribe section, and `tic.py feeds --check`
validates a folder of feeds.

**0.6.35 (10 Dec 2026): a mapping to the OWASP OSINT Verification Standard.** `docs/oovs-mapping.md` reads each of
the ten requirements of OOVS v0.1.0 against the kit: what meets it, and what does not yet (no per-collection purpose
record, no model record in the feed contract, no second approver before release, among others). It keeps source
reliability, information credibility, likelihood and confidence apart in one table, as OOVS asks. It is a mapping,
not an OOVS assessment. The standards move to `tic-standards-1.1`. The page is not copied into programs.

**0.6.34 (9 Dec 2026): the analytic standards, versioned, and a corrections log.** `docs/standards.md`
(`tic-standards-1.0`) gathers the standards every program works to (tradecraft, language key, confidence rubric,
event ladder, sources and withholding, feed contract, history log, method cards, corrections) under one version
number and one change log, with the rule for when the version moves. `corrections/corrections.jsonl`
(`tic-correction/1`) is an append-only log of what a program published that was wrong and the fix;
`tools/build_corrections.py` writes `docs/corrections.md` from it, and `--check` and `tests/test_corrections.py` hold
each line to the format and keep the page in step. Forecast corrections stay in Verdict's ledger. Neither page is
copied into programs.

**0.6.33 (9 Dec 2026): flown launches are Launch's.** Launch's `owns` adds flown launches (each launch of the last
7 days at its pad, from GCAT's launch list joined with Launch Library 2), which its feed carries from method
`launch-1.4` as `launch:flown:*`. Orbit's row keeps the objects cataloged from each launch. Launch's method card says
the same. Registry text only.

**0.6.32 (9 Dec 2026): a method card per program.** `cards/<program>.json` (`tic-method-card/1`) restates each live
program's own method page in five parts: what it measures, the judgments it makes, its baseline, its known failure
modes, and what it shows when a source fails. `tools/build_cards.py` writes `docs/method-cards.md` from the cards
and the registry (name, family, refresh hours, licence and terms); `--check` and `tests/test_cards.py` keep the page
in step and hold every live program to a card. The page is about the whole suite, so `sync.py` does not copy it into
programs.

**0.6.31 (9 Dec 2026): a tradecraft page.** `docs/tradecraft.md` maps each of ICD 203's nine tradecraft standards
to the contract fields that carry it, what the linter does, counts from the live snapshot and where to look.

**0.6.30 (9 Dec 2026): coast towns, and a check before a lint change ships.** `geo.country_at(lat, lon,
within_km=5)` gives a point that falls just outside the thinned rings (Kyrenia, Cyprus) its nearest country; without
`within_km` nothing changes. `tools/sync.py --check` exits 1 for a copy that was edited or lost a file and 3 for a
whole copy that is only behind the kit repo. `tools/lint_live.py` lints every live feed in `vocab/programs.json` with
this kit, so a new lint error can be tried on what the programs publish before they sync it.

**0.6.29 (9 Dec 2026): the privacy guard checks pushes.** The reusable workflow checks a push against the commit
the branch pointed to before it (it passed an empty base and stopped with a git error). With no usable base (empty,
all zeros, or not in the clone) `guard --base` says so and checks the last commit against its parent, or every file
when there is no parent. An added line whose text starts `++ ` is now read as a line, not as a file header.

**0.6.28 (7 Dec 2026): privacy guard.** It also reads WSL and URL-encoded paths and Unicode hyphens, and
`guard --base` checks the commit messages.

**0.6.27 (7 Dec 2026): more lint, and a traceable copy.** New errors: a source that is not an object (it crashed the
linter), a title that is not text, a boolean `coverage_fraction`, and a user-assigned country code (`ZZ`, `QQ`; XK is
allowed). New warnings: a `published_at` more than a day ahead, `data_as_of` after the header's `generated_at`, and a
`sources[].lane` the header's health does not name. A source probe whose newest time is more than a day ahead reads
"up", not "fresh". `tools/sync.py` refuses uncommitted kit files, records the commit in `KIT.json`, and `--check`
exits 1 on a lost file or a copy that is behind.

**0.6.26 (7 Dec 2026): link schemes.** An item's `link`, `visual.url` and each `sources[].url` must be an absolute
http or https address; anything else (`javascript:`, `data:`, a bare path) is a contract error. In COP's snapshot of
7 Dec 2026 22:04Z every one of these fields on 3,119 items passed.

**0.6.25 (7 Dec 2026): checks that were too loose, and two geography fixes.** `geo` follows ISO 3166-1 rather
than Natural Earth's de facto lines: Crimea is UA, the Golan Heights SY, all of Western Sahara EH, and Somaliland and
Northern Cyprus, which had no code, are SO and CY (`tools/build_countries.py`, each moved area named in `part`). A
line or area that crosses the 180th meridian is read as two copies, one either side (`geo.copies()`,
`geo.geometry_bboxes()`), so a 2-degree line at Fiji names Fiji instead of a band of countries around the globe, and
`tips` no longer matches it to every area. The linter now fails a file holding `NaN` or `Infinity` (a browser's
`JSON.parse` refuses the whole file), an impossible time such as month 13 in any time field or in the header's
`generated_at`, and a probability or likelihood term on an observation; a confidence on an observation is a warning,
as is a feed with no items. A probability outside a judgment is still checked against its term, and the JS
`judgmentChips()` draws no chip for an observation. `likelihood.fields()` rounds before it picks the term, so its
output always passes the linter. The history log ends nothing on a run whose feed is empty while every open item's
lane reads well; with some lanes failed, the lanes read well still end their items.

**0.6.24 (4 Dec 2026): contract revision 2.2.** A feed that states `contract_rev: "2.2"` must carry
`subject_id`, `last_change` and `precision_class` on every item and `kit` and `health` in its header; their absence
is an error. All 14 live feeds already send the three item fields on every item. Feeds that state 2.1 are checked as
before. `docs/feed-contract-v2.md` has the revision; `tests/fixtures/good-2.2.geojson` is the worked example.

**0.6.23 (3 Dec 2026): Wake's and Noisefloor's registry rows say what each runs now.** Wake's `owns` names
vessels (identities, AIS tracks, port calls), port calls at 59 ports, AIS gaps and slow spells near Baltic cables and
pipelines, sanctions-listed IMO broadcasts and UKMTO incidents, with their terms; IMB stays planned. Noisefloor's
`owns` adds military aircraft on ADS-B and GNSS interference at sea from AIS, with no ship identities. Registry text
only.

**0.6.22 (3 Dec 2026): an item's own health check time is no edit.** An item that carries its own `health`
member (Noisefloor's lanes do) restamps `health.checked_at` on every run, and 0.6.21 logged that as an edit each
time. `checked_at` inside an item's `health` is now left out of the comparison; any other change to it is still an
edit, and the line carries the whole `health` as published.

**0.6.21 (3 Dec 2026): a filled `last_change` is no edit.** With `fill`, the stored item carries `last_change` and
`last_change_at` that the next build does not, and 0.6.20 logged that as an edit on every run. Both are now left out
of the comparison when the new item does not state them.

**0.6.18 (27 Nov 2026): each program's home layer in the registry.** `vocab/programs.json` (registry version 1.1)
lists the seven layers of the operational environment as the hub draws them (`layers`: systems, human, cyber, ems,
space, air, land, top to bottom), and every program names its one home `layer`: a layer key, `all` for a program that
reads every layer (COP, Verdict), or null for one outside the drawing (Dead Drop). `tips.layers()` and
`tips.program_layer(id)` read them. `family` is unchanged: it stays COP's colour and preset grouping, and one family
can span two layers (Noisefloor is the spectrum; Orbit and Launch are space). Additive: no field changes meaning.

**0.6.17 (27 Nov 2026): "No independent source" in the coverage table, and earlier ladder names keep passing.**
- A place whose only sources are set aside (state media, a party's claim) or are the suite's own is now class
  `no_independent`, "No independent source", not `none`, "Not monitored": something was read there.
  `ladder.coverage_place()` lists the suite's own sources under a new `not_counted` member and names their programs in
  `programs` (before, an item whose sources were all the suite's own left its program out).
  `ladder.coverage_class(independent, uncounted=0)` and the browser module's `coverageClass(independent, uncounted)` or
  `coverageClass(row)` give the class; called with a count alone they answer as before.
- The two ladder rules added in 0.6.13 (a party's claim or state media is verified only on origins; such an item keeps
  tier routine until verified) are notes, not errors, for an item that uses the 0.6.2 names `reported` and
  `corroborated`, so a feed that passed under 0.6.12 passes with the same errors. Under the names `lead` and
  `verified` they stay errors.
- `corroboration.state` or `basis` given as a list or an object is reported as an error instead of stopping the
  linter.
- The actor vocabulary's note (and the schema built from it) states its rule plainly instead of quoting.

**0.6.15 (27 Nov 2026): the draft significance note stays in the kit repo.** `tools/sync.py` no longer copies
`docs/significance.md` (a draft that no program reads) into programs, so a program's `KIT.json` doesn't list it.
No other file changes.

**0.6.14 (27 Nov 2026): the coverage table counts only outside sources.** `ladder.coverage_place()` no longer
counts sources the suite makes itself (`source_type` suite_program, derived, model or machine summary, listed in
`vocab/event_ladder.json`). A program citing another program's reading, or its own model or summary, does not add an
independent source for a place.

**0.6.13 (27 Nov 2026): the event ladder and the coverage table.** [`docs/event-ladder.md`](docs/event-ladder.md)
defines, in one place, the states lead, confirmed and verified for event reports, the promotion rule `ladder-1`, the
rule that a party's claims and state media never verify or raise an item alone, and the coverage-table format
`tic-coverage/1` (several independent sources, one or two, not monitored). The `corroboration` member takes the new
state names, `confirmed_at`, `verified_at`, `geolocation` and `state_media`; `reported` and `corroborated` still pass
as the earlier names of lead and verified, with a note. New: `vocab/event_ladder.json`, `ladder.py`
(`state_of`, `rests_on_claim`, `coverage_place`, `coverage_class`), and `eventState()` and `coverageClass()` in the
browser module.

**0.6.12 (24 Nov 2026): zone list rebuilt from Watchfloor's catalog at 3ab3a28.** The retired zone `17_Horn_of_Africa` keeps its reason without a name. Text only; keys, countries and map points unchanged.

**Tests:** `python tests/test_kit.py`, `python tests/test_history.py`, `python tests/test_cards.py`, `python tests/test_corrections.py` and `node tests/test_js.mjs`.

**Claims.** The methods are aligned with the principles of ICD 203, 206 and 208. Those directives bind US Intelligence
Community elements only; this is an independent, non-commercial research effort, so it never claims compliance. Only
released doctrine is cited.

Code: MIT. Vocabulary files restate public US government and allied publications, credited in each file.

## AI assistance

The Intelligence Company builds and maintains this repository with AI coding agents (Anthropic's Claude Code).
Automated tests run on each pull request.
