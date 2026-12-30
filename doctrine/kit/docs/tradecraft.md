# Tradecraft: where each standard shows in the feeds

Every item a program publishes follows one feed contract (`docs/feed-contract-v2.md`), and the kit's linter reads
each feed against the nine analytic tradecraft standards of ICD 203 (`vocab/icd203.json`). This page maps each
standard to the fields that carry it, what the linter does about them, and where a reader can see it.

**Claim.** The suite takes as its checklist the analytic tradecraft standards that ICD 203 publishes, but the directive binds Intelligence Community elements only, and nobody has certified or assessed the suite against it. Everything here is built from publicly available information.

**Measured.** Every count on this page comes from one copy of COP's merged snapshot
(<https://cop.theintelligence.company/data/today.geojson>), generated at 06:21:17 UTC on 30 Dec 2026. It holds 3,592
items from 14 programs, of which 3,561 are observations and 31 are forecasts. The address always gives the newest
snapshot, so a later count will differ.

## The nine standards

| # | Standard | What an item carries | In the snapshot | Where to look |
|---|---|---|---|---|
| 1 | Properly describes quality and credibility of underlying sources, data, and methodologies | `sources[]`, each with publisher, licence, access time, an Admiralty grade (reliability of the source kept apart from credibility of the information) and an independence group; `method_version`; `coverage_fraction`, the share of expected observations received, where the program states it | 3,592 of 3,592 items name their sources and method version; 4,065 source entries, every one with publisher, licence, grade and access time; 1,348 items state a coverage fraction | Any item on [COP](https://cop.theintelligence.company); `docs/sources-and-withholding.md` |
| 2 | Properly expresses and explains uncertainties associated with major analytic judgments | A judgment carries `probability`, its ICD 203 likelihood term, and a separate `confidence` with `confidence_basis`; an anomaly names its baseline in `baseline_ref` | All 31 forecasts carry the four judgment fields; 378 items name the baseline they were measured against | [Vis](https://vis.theintelligence.company); `docs/language-key.md`, `docs/confidence-rubric.md` |
| 3 | Properly distinguishes between underlying intelligence information and analysts' assumptions and judgments | `kind` (observation, assessment or forecast) and `status_class` on every item | 3,592 of 3,592. An observation that carries a probability or a likelihood term fails the linter, and none here does. Undertow's 323 observations with a confidence level draw a warning, because the contract keeps confidence for judgments | The `kind` field of each item in the snapshot |
| 4 | Incorporates analysis of alternatives | A judgment lists `alternatives[]`, each with the indicator that would tell it apart | All 31 forecasts list the same two alternatives, word for word. The field is filled, but it holds no analysis of any single forecast (see Known limits) | A zone forecast on [Vis](https://vis.theintelligence.company) |
| 5 | Demonstrates customer relevance and addresses implications | `requirement_ids[]` or `warning_problem_id` ties the item to a written requirement in the program's register | 3,592 of 3,592 | `templates/doctrine/` shows the registers; `python tic.py registers` checks them |
| 6 | Uses clear and logical argumentation | A title on every item, a summary on judgments, and complete indicator links (hypothesis, direction, state) | 3,592 titles; 50 items carry an indicator link (Blackout 23, Vigil 12, Context 8, Headwind 3, Noisefloor 2, Cordon 1, Watchfloor 1) | [Blackout](https://blackout.theintelligence.company), [Headwind](https://headwind.theintelligence.company) |
| 7 | Explains change to or consistency of analytic judgments | `last_change` on every item; `change_from_prior`, with `change_reason` when it changed; `supersedes` on updates and cancellations; the history log | 3,592 of 3,592 carry `last_change`; 32 carry `change_from_prior` (Vis 31, Blackout 1), and all 32 say `new`, so none here explains a change | `docs/history-log.md` |
| 8 | Makes accurate judgments and assessments | A forecast carries a resolution rule and `valid_until` | All 31 forecasts carry both. Of the rules, 23 say that Vis does not score the forecast from station weather reports (METARs), and all 23 are for low cloud. The other 8 give the test that Vis applies to those reports | [Vis](https://vis.theintelligence.company) publishes its scores by hazard. [Verdict](https://verdict.theintelligence.company/), the suite's public forecast ledger, scores four of Vis's hazards on a separate record |
| 9 | Incorporates effective visual information where appropriate | A geometry or a `visual` on every item | 3,592 of 3,592 | The map on [COP](https://cop.theintelligence.company) |

## Rules that sit beside the nine

- **Likelihood and confidence are never mixed.** ICD 203 D.6.e(2)(b) says a product must not combine a confidence
  level and a degree of likelihood in one sentence. They are separate fields.
- **Likelihood terms come from the probability.** The term is looked up from the stated probability in ICD 203's
  seven bands (`vocab/likelihood.json`); a term that disagrees with its probability fails the linter.
- **Sourcing uses the citation fields of ICS 206-01**, the Intelligence Community standard for citing publicly and
  commercially available information, and the feeds do not fill all of them. Each of the 4,065 source entries has an
  identifier, a publisher, an access date and a source type. A URL is on 4,045 of them, a source descriptor on 3,922
  and a title on 1,959. Classification fields do not apply, because the suite publishes public information only.
- **A stale feed says so.** COP flags a program whose feed has not been refreshed within its stated hours
  (`vocab/programs.json`), instead of showing old items as current.

## Known limits

- Most of what the suite publishes is measurement. In this snapshot 31 of 3,592 items are judgments, all of them
  Vis forecasts, so standards 2, 4 and 8 rest on one program.
- **The alternatives are standard text.** Every forecast carries the same two. The first says that the weather stays
  below the threshold or passes in brief showers. The second says that a bias between two weather models inflates the
  probability, but 24 of the 31 forecasts rest on one model, so they have no second model to compare. On the
  visibility forecast for Addis Ababa the first indicator is reversed, because it names visibility under 3,000 m,
  which is the event being forecast.
- **Most of the forecasts are not scored.** Of the 31 resolution rules, 23 say so. They are for low cloud, and a station
  report has no direct equivalent of the model's low-cloud fraction. The other 8 are for wind (6), visibility (1) and
  thunderstorms (1). One of those 8 is for Khartoum, and Vis's site lists no report from that station since 2022, so it
  cannot be scored either.
- The linter checks that the fields are present and consistent. From kit 0.6.48 it also warns when judgments in one
  feed list the same alternatives. It cannot check that a stated alternative is a good one or that a source grade is
  deserved. Those are the analyst's work.
- A count of fields is not a measure of accuracy. Forecast accuracy is what a scored ledger shows over time.

## Check it yourself

```
python tic.py lint <feed.geojson>     # pass or fail under each of the nine standards
python tools/lint_live.py             # the same, for every live feed in vocab/programs.json
```

ICD 203 (2 Jan 2015; technical amendment 12 Jun 2023): <https://archive.dni.gov/files/documents/ICD/ICD-203.pdf>.
ICS 206-01 (2 Dec 2024): <https://archive.dni.gov/files/documents/ICD/ICS-206-01.pdf>.
