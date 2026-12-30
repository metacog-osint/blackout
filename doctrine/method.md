# Blackout Method (`blackout-1.2`)

## Purpose

Blackout watches internet connectivity, routing, censorship, submarine cable corridors, provider and satellite
networks, US power and ground stops, and reports that a service is down. Nearly all of what it publishes is a
measurement or a named source's report. It makes one kind of judgment. Each feed item says which it is (`kind`) and
carries the method version (`method_version`).

## What the feed publishes

| Item | `kind` | Indicators |
|---|---|---|
| Cable-corridor outage | **assessment** (tier `warning`), the one judgment | `BO-IND-2`, `BO-IND-5` |
| Country outage (IODA) | observation | `BO-IND-1`, `BO-IND-4` |
| Region outage (IODA) | observation | `BO-IND-23` |
| National access network drop (IODA) | observation | `BO-IND-24` |
| Country censorship rate (OONI) | observation | `BO-IND-3` |
| Cloudflare Radar outages and verified traffic anomalies | observation | `BO-IND-9`, `BO-IND-10` |
| BGP hijacks and route leaks | observation | `BO-IND-11`, `BO-IND-12` |
| Provider networks, provider status feeds, onsets close together | observation | `BO-IND-6`, `BO-IND-7`, `BO-IND-8` |
| Satellite network traffic | observation | `BO-IND-21`, `BO-IND-22` |
| Power: Zaporizhzhya, US states, city night lights, US demand | observation | `BO-IND-13` to `BO-IND-16` |
| US ground stops (FAA) | observation | `BO-IND-17` |
| Public posts, news headlines and NetBlocks reports | observation | `BO-IND-18`, `BO-IND-19`, `BO-IND-20` |

Only the corridor assessment carries a probability, an ICD 203 likelihood term and a confidence. On an observation,
`hypothesis_id` and `direction` say which explanation the reading bears on. They do not say it is true. Tier `anomaly`
marks a reading that stands out or a fresh report, and `routine` marks standing conditions and fixed publishing lines.

## Country outages

IODA's three signals are routed address space (BGP), `/24` blocks answering active probes, and unsolicited traffic
reaching a network telescope (darknet). All three are one source (`ioda-gatech`).

- Each run reads IODA's outage events of the last 24 hours for up to 40 countries, highest IODA score first, and
  measures up to 3 incidents in each (events that start together or run back to back; incidents under 10 minutes are
  not measured). A country gets one record.
- A drop is the median during the incident against the median of the same hours of the 7 days before (an incident of
  24 hours or more uses every point), signal by signal. A signal whose baseline median is under 20 is left out and
  named. A signal that was not read stays unread; nothing is borrowed from another.
- **`BO-IND-1`** (tier `anomaly`): BGP down 25% or more, or active probing down 25% or more while BGP did not hold
  within 5%, for at least 30 minutes. Darknet alone never counts. An incident that has met the rule keeps it, with the
  largest reading taken, until it ends. The present reading is printed beside it. The drop is a median over the whole
  incident, so without this a long outage whose routes come back before its hosts do would fall to `BO-IND-4`.
- **`BO-IND-4`** (`routine`, "single-signal dip"): BGP within 5% while active probing or darknet is down 25% or more.
  Alone it supports a measurement artefact (`BO-H-1C`). When Cloudflare Radar (an outage or a verified anomaly) or
  NetBlocks (a post about connectivity) reports the country within 24 hours of the start, the item is `neutral`,
  because a power failure can look the same: users go offline while their networks' routes stay announced. Other darknet-only dips open in three or more countries at one moment are
  listed once, as a change on the telescope's side.
- **Collection bursts:** when IODA lists events on one signal that start in the same half hour in 20 or more countries,
  that is a fault in the measurement. It is listed once (tier `routine`, supports `BO-H-1C`) and no country in it is
  published from its burst event. A country whose BGP or active probing has an event of its own there is measured from
  that event's start. An event that outlasts the burst by 30 minutes is measured from the burst's end, against the days
  before its own start. A burst ends at the median end of its events. It holds a country back for 6 hours at most,
  because the flags of some bursts stay open for days.
- Drops between 20% and 25% are not published alone. They are kept for the corridor check.
- **`BO-IND-23`** (tier `anomaly`, region outages): IODA's region series (first-level divisions such as states and
  provinces), read the same way for BGP and active probing (darknet is too thin there). Each run takes IODA's region
  events of the last 24 hours that started within 3 days (dozens of regions carry an event open for weeks), one
  incident a region, the 25 highest IODA scores. The line is `BO-IND-1`'s; a fall in active probing alone while BGP
  holds within 5% is left out. Regions of a country that already has a `BO-IND-1` outage are left out too. IODA gives
  the region's country but no coordinates, so a region item has no map point. OONI is read by country and is not
  weighed for a region, so the item stays `neutral`. IODA's network (ASN) events are not read as a whole: hundreds of
  networks a day carry one, and a size floor keeps enterprise and cloud routing changes rather than access networks.
- **`BO-IND-24`** (tier `anomaly`, national access networks): a fixed list of 44 consumer networks in 23 of the
  countries Watchfloor follows, chosen from APNIC Labs' estimates of users per network (stats.labs.apnic.net, 60
  days to 23 Dec 2026). Most countries have their two largest networks on the list. Ukraine and Iran have three, and
  Russia, Lebanon, Yemen and Ethiopia have one, because the next network is too thin to measure or not identified.
  Countries with one national network (North Korea, Eritrea, Cuba) are left out, as their country series is that
  network. Each network's BGP and active probing are measured against the 7 days before, as for the provider
  networks below. The line is 15% for 60 minutes, and a signal whose 7-day median is under 20 is left out and named.
  On 18-25 Dec 2026 the provider line (5% for 30 minutes) fired on 145 of 350 network-days, nearly all of them single
  30-minute dips in thin probing series. This line fired on 7 of 308, on three networks with falls of 15-30% lasting
  an hour or more. The place is the network's
  country, with no map point. A drop on one network doesn't tell a shutdown from a power fault or a routing change
  at the operator, so the item stays `neutral`.

### What OONI adds

For up to 10 `BO-IND-1` outages a run, OONI is read in the country's own outage hours (up to 24) and compared with the
same hours of the 5 days before. Blocking rose when the outage hours hold at least 50 measurements, at least 15% of
them are confirmed blocks or anomalies, and that rate is at least twice the earlier one. The earlier hours must hold at least 10 measurements; with fewer there is no earlier
rate, and the item says so.

- **Blocking rose:** `BO-H-1A`, direction `supports`, which supports a shutdown. The site and app tests that rose the
  same way are named. There is no probability until Verdict has scored this reading.
- **Otherwise:** direction `neutral`. The item says whether OONI was not read, had too few measurements or showed no
  rise. A drop alone does not tell a shutdown from a power or physical fault (`BO-H-1B`).
- **In a flagged cable corridor:** `BO-H-2A`; the item points to the corridor assessment.

### Context on an outage

These are added beside the measurement and change neither its tier, direction nor any judgment: a note when the
headline signal returned under 90% of the expected readings; the z-score; what IODA, Cloudflare Radar and NetBlocks
each have for the country within 24 hours; percent of normal; the ITU count of people online (an upper bound, not
users affected); Access Now's shutdown history; OONI's published Findings with overlapping dates; and government
orders on Blackout's own register (`blackout/acknowledged.json`) covering those dates.

### How often the rule is right

The rule was replayed over 21 September to 26 December 2026 and compared with what other sources reported. Cloudflare
Radar reported 11 nationwide outages in that time. The rule showed 2 of them as an outage, 6 only as a dip in one
signal, and 3 not at all. NetBlocks posted 262 reports on whole countries since April 2023, and the rule showed 54 of
them as an outage. It showed 19 of the 25 reports of shutdowns for exams, and 3 of the 78 that name a power failure. The
rule showed 30 outages in the period, about 2 a week, and no source in this count had reported 20 of them. A country
that is missing from the Outages tab may still have an outage. The rule, every count and the limits are in
[docs/outage-detector-evaluation.md](../docs/outage-detector-evaluation.md).

### Outage hours in the daily series

`data/trends.json` counts, for each country and UTC day, the hours inside a BGP or active-probing event that IODA lists.
The Trends tab and the quarterly pages use these hours. The file names every event that is left out or cut:

- A collection burst is left out. That is 20 or more countries with an event on one signal in the same half hour.
- An event of 3 days or more is left out when it starts as its signal returns from a data gap and the signal is back at
  its earlier level.
- An active-probing event of 3 days or more counts only through the last UTC day on which the signal's median was 20% or
  more under its median of the 14 days before the event, once a later reading shows the signal back. A fall too short to
  lower any day's median counts through the day it began. IODA can keep such an event open for weeks: North Macedonia's
  event of 26 November 2026 was still open on 30 December, although every daily median since 30 November was within 20%
  of the earlier level.

## Cable corridors

Five hand-compiled corridors, checked against TeleGeography's public map (no TeleGeography data is copied): Red Sea /
Bab el-Mandeb, Baltic Sea / Gulf of Finland, Taiwan and Luzon Straits, Eastern Mediterranean / Levant, and West Africa.
An assessment is published when:

- BGP or active probing drops 20% or more in two or more of a corridor's countries, starting within 2 hours of each
  other (`BO-IND-2`), or
- one such country coincides with an Elements or Wake item whose own position is within 50 km of one of the corridor's
  landing stations or chokepoint (`BO-IND-5`). From Wake, only gaps in a ship's AIS signal and slow spells near a
  subsea line count, never its ship counts at straits and ports.

Darknet never counts, and single-signal dips are left out. The assessment supports a physical cable fault (`BO-H-2A`)
at probability 0.75, or 0.85 with such an item nearby. Confidence is separate and follows the doctrine kit's rules.
The item names the other explanation, independent shutdowns in neighbouring states, and how to tell them apart: a rise
in OONI blocking before the drop, or a published order.

## Censorship

For Iran, Russia, Myanmar, Sudan, Pakistan and Venezuela, confirmed blocks plus anomalies over all OONI measurements
in 7 days. A rate of 15% or more over at least 50 measurements (`BO-IND-3`) is listed as a `routine` observation that
supports `BO-H-1A` as a standing condition. It says nothing about any one outage, and is left out when that country's
outage already shows blocking rising.

## Cloudflare Radar and routing

Radar's annotated outages and verified traffic anomalies are listed while ongoing or ended within 72 hours. The cause
Cloudflare states sets the hypothesis: government-directed supports `BO-H-1A`; power outage or military action,
`BO-H-1B`; cable cut, `BO-H-2A`. Any other stated cause counts against a shutdown (`refutes` `BO-H-1A`). No cause, an
unknown cause and a verified anomaly are `neutral`. Blackout does not assess the cause.

Origin hijacks are listed at Cloudflare confidence 8 or above seen by 25 or more route-collector peers, and leaks at
100 or more prefixes seen by 25 or more peers. Intent is not assessed.

## Provider watch (`BO-WP-3`)

Everything here is an observation with direction `neutral`.

- **Networks** (`BO-IND-6`): IODA BGP and active probing on Starlink AS14593, Amazon AS16509, Microsoft AS8075, and
  Google AS15169 and AS396982; 5% or more under the median of the 7 days before for at least 30 minutes. The window is
  IODA's own outage events on the network, else the longest run of points 5% or more low in the last 24 hours, else the
  last 3 hours.
- **Status feeds** (`BO-IND-7`): incidents a provider lists as open (AWS, Google Cloud, Google Workspace, Azure,
  Microsoft 365, Apple, Cloudflare, Akamai, Zoom, Slack, Starlink, GitHub, Viasat MSS). An incident is an `anomaly` while
  its provider's last update (or its start) is less than a day old, or when the feed gives no time; after that it is
  `routine`. With no update in 14 days it is also listed as long-running.
- **Onsets close together** (`BO-IND-8`): two or more providers within 2 hours. That does not by itself show a shared
  cause or a cascade.

The hypotheses say what would tell the cases apart: a network outage at the provider (`BO-H-3A`); a service outage
with the network still reachable (`BO-H-3B`); concurrent outages at several providers (`BO-H-3C`); and a measurement
artefact or unsupported claim (`BO-H-3D`).

**Satellite traffic.** A network's request volume on Cloudflare Radar under 70% of its normal for the same weekday and
hours on two runs in a row (`BO-IND-21`), or Starlink worldwide under 60% of an hour's normal (`BO-IND-22`). It is the
network's traffic, not its users, and is not called an outage.

## Space weather beside outages (page only)

The page shows the space weather measured in a row's own hours, read from Noisefloor's published files (contract
`nf-swx/1`): the highest 3-hour window on NOAA's G, R and S scales that meets those hours, and any ICAO space weather
advisory for satellite communications in force then.

- An open report from a satellite provider (Starlink, Viasat), Starlink's network when IODA shows it down, and a flagged
  satellite traffic drop show the levels whatever they are.
- A country outage shows them only when a window in its hours reached G3 (Kp 7- or more), with NOAA's own words on power
  systems at that level.
- Hours that were not read are named and never called quiet.

It is a fact measured at the same time, not evidence of a cause. It is in `data/space-weather.json` and not in the feed:
it changes no item, direction, hypothesis or source health. How often country drops fall in G3 storms anyway was
counted from March 2022 to 15 December 2026 by a rule fixed beforehand: no more often than chance, in all countries and
in high-latitude ones. The rule and every count are in
[docs/space-weather-base-rate.md](../docs/space-weather-base-rate.md).

## Power, ground stops and reports

- **Zaporizhzhya** (`BO-IND-13`): the IAEA's newest numbered update says the plant has no off-site power or a single
  line. Quoted.
- **US states** (`BO-IND-14`): more than 50,000 meters out among the utilities reporting to ODIN.
- **City night lights** (`BO-IND-15`): a watched city's newest clear night (NASA Black Marble) 40% or more below the
  median of its clear nights in the 14 before.
- **US demand** (`BO-IND-16`): a balancing authority's demand 25% or more below what its day-ahead forecast usually
  implies for 3 hours in a row (EIA-930). Demand at 1% of the forecast or less is a probable reporting gap. It is left
  out of the rule, and 3 such hours in a row are listed apart, tier `routine`.
- **Ground stops** (`BO-IND-17`): FAA stops for every airport, for a whole airline, at a carrier's request at two or
  more airports, or with an equipment or communications outage as the condition.
- **Public posts** (`BO-IND-18`): at least 30 Bluesky posts in 6 hours naming a watched US service with "down" or
  "outage", and at least 5 times its usual. Counts only.
- **News headlines** (`BO-IND-19`): at least 5 headlines from 3 outlets in 6 hours (GDELT), and at least 5 times usual.
- **NetBlocks** (`BO-IND-20`): its posts of the last 72 hours, quoted and linked.

Public and press reports are not outages Blackout measured, and the company has not confirmed them.

## Gaps and no data

- A source that fails on a run publishes no items on that run. Blackout does not keep the last ones or fill them in.
  The failure is listed under `collection.problems` in `data/snapshot.json`, the page names the source beside its time
  stamp (in a red "Incomplete collection" notice when it is IODA, OONI or Cloudflare Radar), and the feed's `health` marks that source `failing` with its last success. A partial failure (one network, one status
  feed) marks it too. **An item that disappears while its source is failing has not been shown to have ended.**
- **IODA unread:** no country or region outages and no corridor check. They are unknown, not zero.
- **OONI unread:** no censorship rate, and an outage item says OONI was not read and stays `neutral`. It never reads as
  "no blocking". Under 50 measurements is too few to read.
- **Provider status feed unread:** its items are missing. A feed that was read and is empty means the provider lists
  nothing, not that it is up (`BO-ASM-4`).
- **Cloudflare Radar unread:** no Radar items. A satellite reading whose all-traffic control cannot be read is not
  flagged.
- **Elements or Wake items unread:** `BO-IND-5` cannot be met.
- Some readings already made are carried between runs to avoid reading them again (night lights, EIA-930 hours, GDELT
  counts). `data/trends.json` and `data/netblocks.json` keep their last copy, marked stale, when not rebuilt. The page,
  not the feed, shows the last IAEA reading with its date.
- A live run never falls back to test data, and a feed that is not live is not deployed.

## Known limits

- A drop in IODA does not say why.
- The country rule misses most nationwide power failures. It shows them as a dip in one signal, or not at all.
- IODA's signals measure routed addresses, responding blocks and unsolicited traffic, not people. Throttling, a
  platform block or a mobile-only cut can leave all three unchanged.
- Outages are measured by country. A cut confined to one city or district may not move its country's signal.
- OONI relies on volunteers' probes: they are few in some countries, and none upload during a total cut (`BO-ASM-3`,
  strained).
- The shutdown reading has not been scored by Verdict, and the corridor probabilities are fixed values that have not
  been calibrated.
- Corridor membership is by country, so two unrelated faults in two countries of one corridor within 2 hours look like
  one cut. A fault far along a cable can fall outside the 50 km check.
- Radar, NetBlocks, provider, public and press items are what those sources say. Providers post late or not at all.
- ODIN counts only the utilities that report to it, and has not answered since 11 Dec 2026 (every address returns
  HTTP 404); Blackout still tries it every run, and until it answers US county outages are unknown, not zero. Night lights need clear skies. Satellite traffic is only what
  reaches Cloudflare, and the 60% line of `BO-IND-22` was chosen on the same five events it was tested on.
