# Tradecraft: where each standard shows in the feeds

Every item a program publishes follows one feed contract (`docs/feed-contract-v2.md`), and the kit's linter reads
each feed against the nine analytic tradecraft standards of ICD 203 (`vocab/icd203.json`). This page maps each
standard to the fields that carry it, what the linter does about them, and where a reader can see it.

**Claim.** Aligned with ICD 203, 206 and 208 principles. The directives bind Intelligence Community elements only; this suite is not one, so it never claims compliance. Everything here is built from publicly available information.

**Measured.** The counts below were taken on 9 Dec 2026 from COP's merged snapshot
(<https://cop.theintelligence.company/data/today.geojson>): 3,277 items from 14 programs, of which 3,246 are
observations and 31 are forecasts. They change with every run; `python tools/lint_live.py` and
`python tic.py lint <feed>` give today's.

## The nine standards

| # | Standard | What an item carries | In the snapshot | Where to look |
|---|---|---|---|---|
| 1 | Properly describes quality and credibility of underlying sources, data, and methodologies | `sources[]`, each with publisher, licence, access time, an Admiralty grade (reliability of the source kept apart from credibility of the information) and an independence group; `method_version`; `coverage_fraction` where coverage is partial | 3,277 of 3,277 items name their sources and method version; 3,749 source entries, every one with publisher, licence, grade and access time; 1,194 items state a coverage fraction | Any item on [COP](https://cop.theintelligence.company); `docs/sources-and-withholding.md` |
| 2 | Properly expresses and explains uncertainties associated with major analytic judgments | A judgment carries `probability`, its ICD 203 likelihood term, and a separate `confidence` with `confidence_basis`; an anomaly names its baseline in `baseline_ref` | All 31 forecasts carry the four judgment fields; 340 items name the baseline they were measured against | [Vis](https://vis.theintelligence.company); `docs/language-key.md`, `docs/confidence-rubric.md` |
| 3 | Properly distinguishes between underlying intelligence information and analysts' assumptions and judgments | `kind` (observation, assessment or forecast) and `status_class` on every item | 3,277 of 3,277. An observation that carries a probability or a likelihood term fails the linter, so a measurement is never dressed as a judgment | The `kind` field of each item in the snapshot |
| 4 | Incorporates analysis of alternatives | A judgment lists `alternatives[]`, each with the indicator that would tell it apart | All 31 forecasts list alternatives | A zone forecast on [Vis](https://vis.theintelligence.company) |
| 5 | Demonstrates customer relevance and addresses implications | `requirement_ids[]` or `warning_problem_id` ties the item to a written requirement in the program's register | 3,277 of 3,277 | `templates/doctrine/` shows the registers; `python tic.py registers` checks them |
| 6 | Uses clear and logical argumentation | A title on every item, a summary on judgments, and complete indicator links (hypothesis, direction, state) | 3,277 titles; 69 items carry an indicator link (Blackout 29, Headwind 23, Vigil 9, Noisefloor 4, Watchfloor 2, Context 2) | [Blackout](https://blackout.theintelligence.company), [Headwind](https://headwind.theintelligence.company) |
| 7 | Explains change to or consistency of analytic judgments | `last_change` on every item; `change_from_prior`, with `change_reason` when it changed; `supersedes` on updates and cancellations; the history log | 3,277 of 3,277 carry `last_change`; 35 carry `change_from_prior` (Vis 31, Blackout 4) | `docs/history-log.md` |
| 8 | Makes accurate judgments and assessments | A forecast carries a resolution rule and `valid_until`, so it can be scored | All 31 forecasts | [Verdict](https://metacog-osint.github.io/verdict/), the suite's public forecast ledger |
| 9 | Incorporates effective visual information where appropriate | A geometry or a `visual` on every item | 3,277 of 3,277 | The map on [COP](https://cop.theintelligence.company) |

## Rules that sit beside the nine

- **Likelihood and confidence are never mixed.** ICD 203 D.6.e(2)(b) says a product must not combine a confidence
  level and a degree of likelihood in one sentence. They are separate fields.
- **Likelihood terms come from the probability.** The term is looked up from the stated probability in ICD 203's
  seven bands (`vocab/likelihood.json`); a term that disagrees with its probability fails the linter.
- **Sourcing follows ICS 206-01**, the Intelligence Community standard for citing publicly and commercially
  available information: originator, identifier, title, publication or access date, source type, outlet, URL and a
  source descriptor. Classification fields do not apply, because the suite publishes public information only.
- **A stale feed says so.** COP flags a program whose feed has not been refreshed within its stated hours
  (`vocab/programs.json`), instead of showing old items as current.

## Known limits

- Most of what the suite publishes is measurement. On 9 Dec 2026, 31 of 3,277 items were judgments, all of them
  Vis forecasts, so standards 2, 4 and 8 rest on one program in that snapshot.
- The linter checks that the fields are present and consistent. It cannot check that a stated alternative is a
  good one or that a source grade is deserved; those are the analyst's work.
- A count of fields is not a measure of accuracy. Forecast accuracy is what a scored ledger shows over time.

## Check it yourself

```
python tic.py lint <feed.geojson>     # pass or fail under each of the nine standards
python tools/lint_live.py             # the same, for every live feed in vocab/programs.json
```

ICD 203 (2 Jan 2015; technical amendment 12 Jun 2023): <https://archive.dni.gov/files/documents/ICD/ICD-203.pdf>.
ICS 206-01 (2 Dec 2024): <https://archive.dni.gov/files/documents/ICD/ICS-206-01.pdf>.
