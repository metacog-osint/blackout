# How often the country outage rule is right

This page held the counting rule before anything was counted. A first count on 30 December 2026 had a fault in how it
read the signals. The fault and its correction are described below. The corrected count has not been run yet, and the
counting rule stays as it was.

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
  can differ slightly from the one that was published.
- Two versions of the rule were live in the period. The replay applies the present version to all of it.
- The present rule was changed after faults seen on 9, 10 and 15 December 2026, so those days are no independent test.
- Government shutdowns listed by Access Now are left out, because the list states no licence.

## The first count and its correction
The [first count](https://github.com/metacog-osint/blackout/actions/runs/52748524411) was made on 30 December 2026. It
showed 2 of the 11 nationwide outages as an outage and 6 as a dip. It also showed 51 of the 262 NetBlocks reports as an
outage. It gave 29 outage episodes, and 19 of them had no report from another source.

The replay was then compared with the readings in the site's own log, `history/log`, and the two did not agree on short
falls. IODA keeps a point every 5 or 10 minutes. It sends the site one mean for each half hour, and the replay had read
the points themselves. For Sierra Leone on 19 December the site had read a BGP fall of 19.8% and showed an outage, while
the replay read no BGP fall and showed a dip. For Paraguay on 9 December the site had read a BGP fall of 24.8% and the
replay 5.1%.

The replay now takes the mean of IODA's points in each half hour, as IODA does. The recorded answers in
`tests/fixtures` confirm the steps, and the counting rule above has not changed. Three things are added that change no
count:
- The replay's readings are compared with every reading in the log that belongs to a scheduled run.
- Each report shows the signals on which IODA lists an event in its window.
- Each nationwide outage shows the largest fall of BGP and of active probing in one half hour.

## Results
The corrected count has not been run yet.

## Run it again
```
python tools/outage_replay.py run --cache DIR --out outage-detector-evaluation.json
python tools/outage_replay.py report outage-detector-evaluation.json
```
With `--own-steps`, `run` repeats the first count. The workflow `outage-replay` runs all of this by hand on GitHub.
