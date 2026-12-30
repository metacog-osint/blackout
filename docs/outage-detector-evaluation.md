# How often the country outage rule is right

**Result.** The rule was replayed over 21 September to 26 December 2026. Cloudflare Radar reported 11 nationwide outages
in that time. The rule showed 2 of them as an outage, 6 only as a dip in one signal, and 3 not at all. NetBlocks posted
262 reports on whole countries since April 2023, and the rule showed 54 of them as an outage. It showed 19 of the 25
reports of shutdowns for exams, and 3 of the 78 that name a power failure. The rule showed 30 outages in the period,
about 2 a week, and no source in this count had reported 20 of them. A country that is missing from the Outages tab may
still have an outage.

The counting rule below was published before the first count, which was run on 30 December 2026. That count had a fault
in how it read the signals. [The correction](#the-first-count-and-its-correction) is described below.

## The question
Blackout shows a country as having an outage when IODA's signals meet indicator BO-IND-1. It shows a dip when one
signal alone falls, which is BO-IND-4. This evaluation asks two things. How many outages reported by other sources did
the rule show? How many of the outages it showed did no other source report?

## The rule under test
Method `blackout-1.2`, in [ioda.py](../blackout/ioda.py), is tested as it stands. BO-IND-1 needs a fall of 25% or more
in BGP or active probing that lasts 30 minutes or more. BO-IND-4 is a fall of 25% or more in active probing or the
darknet while BGP falls by less than 5%.

[The replay](../tools/outage_replay.py) calls the function that the site itself runs. It calls it at each scheduled run
time, at 45 minutes past 01, 05, 09, 13, 17 and 21 UTC. Each call sees only what had happened by that time. The kept
peak and the known collection bursts pass from one run to the next, as they do on the site.

## The data
- **Signals and events:** [IODA](https://ioda.inetintel.cc.gatech.edu/), Georgia Tech, read once for this count.
- **Cloudflare Radar outages:** the 47 outages in `history/trends-days.jsonl` from 21 September to 26 December 2026
  (CC BY-NC 4.0). Radar calls 11 of them nationwide. The others are regional or concern one network or platform, and a
  country rule is not built to catch them.
- **NetBlocks reports:** posts since April 2023 in `history/netblocks-index.jsonl`. A post counts when it is labelled
  Confirmed, is about connectivity and names one country and no region, service or network. A country's posts within 72
  hours of the last counted post are the same report. The parse is mechanical, so some of these reports concern only a
  part of the country. Most reports on the United States concern storms in a few states, so the total is also given
  without them.

## The counts, fixed before the run
1. **An episode** is one country's incident as the site would have published it, over all its runs. Two records are the
   same episode when their starts are within two hours.
2. **A Radar outage is caught** when an episode that met BO-IND-1 began on the outage's UTC day, or within six hours
   before or after that day. The stored record has a day and no hour.
3. **A NetBlocks report is caught** when such an episode began between 24 hours before the post and two hours after it.
4. **Recall** is the share caught of the reports that could be judged. When the only episode in the window met
   BO-IND-4, the report counts as shown only as a dip, which is a miss. When IODA did not answer for the country and no
   outage was shown, the report counts as not readable and is left out of the share.
5. **Chance:** the test for the nationwide Radar outages is repeated in the same countries 7 and 14 days earlier and
   later, where those days fall in the period.
6. **An episode is reported** when one of these named its country at the time: a Radar outage of any type, a traffic
   anomaly that Radar verified, or a NetBlocks connectivity post of any kind. The windows are those of points 2 and 3.
7. **An episode that is not reported is a possible false flag.** The count is an upper limit on false flags. Small
   outages often go unreported, and nobody has checked these episodes one by one.
8. **By cause:** the reports are counted under the cause that Radar gives, and under each cause that a NetBlocks post
   names. A post with two causes is counted under both.

The episodes counted in points 6 and 7 began from 21 September to 26 December 2026, in any country.

## Limits known before the run
- The main recall figure rests on 11 nationwide outages, so its range will be wide.
- IODA may have changed its list of events since the day. The replay reads today's list and assumes that each event was
  listed as soon as it began.
- The site reads each signal in steps chosen to give at most 600 points. The replay reads IODA's own steps, so a drop
  can differ slightly from the one that was published. (The first count showed that the difference can be large. The
  replay now reads the site's steps, as described below.)
- Two versions of the rule were live in the period. The replay applies the present version to all of it.
- The present rule was changed after faults seen on 9, 10 and 15 December 2026, so those days are no independent test.
- Government shutdowns listed by Access Now are left out, because the list states no licence.

## The first count and its correction
The [first count](https://github.com/metacog-osint/blackout/actions/runs/52748524411) was compared with the readings in
the site's own log, `history/log`, and the two did not agree on short falls. IODA keeps a point every 5 or 10 minutes.
It sends the site one mean for each half hour, and the replay had read the points themselves. For Sierra Leone on 19
December the site had read a BGP fall of 19.8% and showed an outage, while the replay read no BGP fall and showed a dip.

The replay now takes the mean of IODA's points in each half hour, as IODA does. The recorded answers in `tests/fixtures`
confirm the steps, and the counting rule above has not changed. The correction moved the results little:

| | First count | Corrected count |
|---|---|---|
| Nationwide Radar outages shown as an outage | 2 of 11 | 2 of 11 |
| NetBlocks reports shown as an outage | 51 of 262 | 54 of 262 |
| Outages the rule showed | 29 | 30 |
| Of these, not reported by another source | 19 | 20 |
| Dips the rule showed | 224 | 206 |

Four things were added after the first count, and none of them changes a count. The replay is compared with the site's
log. Each report lists the signals on which IODA had an event. Each nationwide outage has its largest fall in one half
hour. The dips are split by signal.

## Results

### Main findings
- **Nationwide outages.** The rule showed Eswatini on 29 September and Paraguay on 9 December as outages. It showed
  Namibia, Guam, Guyana, Aruba, Côte d'Ivoire and French Polynesia only as dips, because active probing fell and BGP did
  not. It showed nothing for Panama, Sri Lanka and Pakistan. IODA listed no event there, and active probing fell by less
  than 20% in every half hour. For all eight that the rule showed, the episode began within 15 minutes of the start that
  Radar gives. Two of 11 is 18%, and with so few outages the 95% range runs from 5% to 48%.
- **Power failures.** A power failure takes homes and phone masts offline while the networks' routes stay announced.
  Active probing falls, BGP holds, and the rule calls that a dip. It showed 1 of Radar's 12 power failures as an outage
  and 6 as a dip. Of the 78 NetBlocks reports that name a power failure, it showed 3 as an outage and 21 as a dip.
- **Shutdowns.** The rule does better when a government orders the shutdown. It showed 19 of the 25 NetBlocks reports of
  shutdowns for exams, and 16 of those 19 were in Iraq. It showed 22 of the 46 reports that name a shutdown.
- **Why reports are missed.** The rule measures only what IODA lists. For 146 of the 175 NetBlocks reports that it did
  not show, IODA listed no event in that country at the time, apart from collection bursts. Lowering the threshold would
  not change that.
- **Outages that nobody else reported.** Radar or NetBlocks had reported 10 of the 30 outages, and 6 of those 10 were in
  Iraq. The other 20 are possible false flags. Eight of them were on small islands: Nauru, Saint Martin, Palau, Saint
  Kitts and Nevis, Tuvalu and Micronesia. An outage there can pass without a public report.
- **Dips.** Radar or NetBlocks had reported trouble for 13 of the 65 dips in active probing, and for 6 of the 141 dips
  in the darknet alone.
- **Chance.** In the same countries 7 and 14 days before and after the nationwide outages, the rule showed nothing on
  any of the 43 days checked.

### How well the replay matches the site
The site's log holds 249 readings of country outages, published from 18 November on, that fall in the replayed days. Of
these, 74 came from runs outside the schedule and were not compared. Another 16 have no counterpart in the replay, and 8
of them belong to the collection burst of 10 December, which the present rule leaves out.

The other 159 all meet the same indicator in the replay. BGP agrees within one point in 156 of 159 readings, active
probing in 158 of 158, and the darknet in 106 of 115. The largest BGP difference is in Paraguay on 9 December at 05:45
UTC, where the site published a fall of 24.8% and the replay reads 5.1%. Without the newest half hour the replay reads
25.3%, so the site had probably read IODA before the last points were in. Both readings meet BO-IND-1.

<!-- Tables: python tools/outage_replay.py report docs/outage-detector-evaluation.json -->
### Recall against Cloudflare Radar

| Radar outages | Reports | Shown as an outage | Shown only as a dip | Not shown | Not readable | Recall | 95% range |
|---|---|---|---|---|---|---|---|
| Nationwide | 11 | 2 | 6 | 3 | 0 | 18.2% | 5.1 to 47.7% |
| The same countries 7 and 14 days away | 43 | 0 | 0 | 43 | 0 | 0% | 0 to 8.2% |
| Network | 22 | 1 | 0 | 21 | 0 | 4.5% | 0.8 to 21.8% |
| Platform | 1 | 0 | 0 | 1 | 0 | 0% | 0 to 79.3% |
| Regional | 13 | 5 | 2 | 6 | 0 | 38.5% | 17.7 to 64.5% |

### The nationwide outages, one by one

The last two columns give the largest fall in one half hour of the window, outside collection bursts.

| Country | UTC day | Cause Radar gives | Shown as | IODA listed an event on | BGP | Active probing |
|---|---|---|---|---|---|---|
| Eswatini | 2026-09-29 | Power outage | an outage | BGP, active probing | 53% | 66.8% |
| Panama | 2026-10-09 | Natural disaster | nothing | no signal | 0.5% | 13.1% |
| Namibia | 2026-10-14 | Power outage | a dip | active probing | 0% | 33.8% |
| Guam | 2026-10-17 | Natural disaster | a dip | active probing | 0.3% | 72.1% |
| Sri Lanka | 2026-10-17 | Power outage | nothing | no signal | 0% | 19.6% |
| Guyana | 2026-10-30 | Power outage | a dip | active probing | 0% | 34.9% |
| Aruba | 2026-11-05 | Power outage | a dip | active probing | 0.4% | 77.8% |
| Pakistan | 2026-11-18 | Unknown | nothing | no signal | 0% | 13.6% |
| Côte d'Ivoire | 2026-11-23 | Power outage | a dip | darknet, active probing | 0% | 55.7% |
| French Polynesia | 2026-12-03 | Power outage | a dip | active probing | 0% | 26.2% |
| Paraguay | 2026-12-09 | Weather | an outage | BGP, active probing | 69.5% | 81.5% |

### Radar outages by cause

| Cause Radar gives | Reports | Shown as an outage | Shown only as a dip | Not shown | Not readable | Recall | 95% range |
|---|---|---|---|---|---|---|---|
| Cable cut | 5 | 1 | 0 | 4 | 0 | 20% | 3.6 to 62.4% |
| Government directed | 7 | 5 | 1 | 1 | 0 | 71.4% | 35.9 to 91.8% |
| Maintenance | 1 | 0 | 0 | 1 | 0 | 0% | 0 to 79.3% |
| Military action | 6 | 0 | 0 | 6 | 0 | 0% | 0 to 39% |
| Natural disaster | 2 | 0 | 1 | 1 | 0 | 0% | 0 to 65.8% |
| Network problem | 2 | 0 | 0 | 2 | 0 | 0% | 0 to 65.8% |
| Power outage | 12 | 1 | 6 | 5 | 0 | 8.3% | 1.5 to 35.4% |
| Technical problem | 4 | 0 | 0 | 4 | 0 | 0% | 0 to 49% |
| Unknown | 7 | 0 | 0 | 7 | 0 | 0% | 0 to 35.4% |
| Weather | 1 | 1 | 0 | 0 | 0 | 100% | 20.7 to 100% |

### Recall against NetBlocks

| Whole-country reports | Reports | Shown as an outage | Shown only as a dip | Not shown | Not readable | Recall | 95% range |
|---|---|---|---|---|---|---|---|
| All | 262 | 54 | 33 | 175 | 0 | 20.6% | 16.2 to 25.9% |
| Without the United States | 229 | 54 | 32 | 143 | 0 | 23.6% | 18.5 to 29.5% |
| 2023 | 81 | 25 | 6 | 50 | 0 | 30.9% | 21.9 to 41.6% |
| 2024 | 89 | 12 | 13 | 64 | 0 | 13.5% | 7.9 to 22.1% |
| 2025 | 53 | 12 | 5 | 36 | 0 | 22.6% | 13.5 to 35.5% |
| 2026 | 39 | 5 | 9 | 25 | 0 | 12.8% | 5.6 to 26.7% |

### NetBlocks reports by cause

| Cause named in the post | Reports | Shown as an outage | Shown only as a dip | Not shown | Not readable | Recall | 95% range |
|---|---|---|---|---|---|---|---|
| Cable | 15 | 5 | 2 | 8 | 0 | 33.3% | 15.2 to 58.3% |
| Cyberattack | 17 | 2 | 1 | 14 | 0 | 11.8% | 3.3 to 34.3% |
| Earthquake | 6 | 1 | 0 | 5 | 0 | 16.7% | 3 to 56.4% |
| Election | 12 | 5 | 0 | 7 | 0 | 41.7% | 19.3 to 68% |
| Exams | 25 | 19 | 1 | 5 | 0 | 76% | 56.6 to 88.5% |
| Fire | 11 | 2 | 1 | 8 | 0 | 18.2% | 5.1 to 47.7% |
| None named | 47 | 13 | 2 | 32 | 0 | 27.7% | 16.9 to 41.8% |
| Power | 78 | 3 | 21 | 54 | 0 | 3.8% | 1.3 to 10.7% |
| Protest | 16 | 3 | 1 | 12 | 0 | 18.8% | 6.6 to 43% |
| Restriction | 19 | 8 | 1 | 10 | 0 | 42.1% | 23.1 to 63.7% |
| Shutdown | 46 | 22 | 2 | 22 | 0 | 47.8% | 34.1 to 61.9% |
| Strike | 23 | 3 | 1 | 19 | 0 | 13% | 4.5 to 32.1% |
| Technical | 7 | 1 | 1 | 5 | 0 | 14.3% | 2.6 to 51.3% |
| Weather | 71 | 2 | 10 | 59 | 0 | 2.8% | 0.8 to 9.7% |

### What the rule flagged

| Shown as | Episodes | Countries | A week | Reported by a source | Not reported |
|---|---|---|---|---|---|
| An outage (BO-IND-1) | 30 | 20 | 2.2 | 10 | 20 |
| A dip in one signal (BO-IND-4) | 206 | 62 | 14.9 | 19 | 187 |
| Dips in active probing | 65 | 39 | 4.7 | 13 | 52 |
| Dips in the darknet alone | 141 | 28 | 10.2 | 6 | 135 |

## Run it again
```
python tools/outage_replay.py run --cache DIR --out docs/outage-detector-evaluation.json
python tools/outage_replay.py report docs/outage-detector-evaluation.json
```
With `--own-steps`, `run` repeats the first count. `trace` prints what each run read for one country. The workflow
`outage-replay` runs all of this by hand on GitHub. Every episode and report behind the tables is in
[outage-detector-evaluation.json](outage-detector-evaluation.json).
