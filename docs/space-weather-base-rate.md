# Do outages fall in strong geomagnetic storms more often than chance?

Blackout shows the space weather measured in an outage's own hours. A line beside an outage invites the reader to
join the two, so this check asks how often they coincide anyway. The rule below was fixed before any storm hour was
compared with any outage.

## Rule

**Storms.** Every 3-hour window from 1 March 2022 to 15 December 2026 (UTC) whose planetary Kp is 7- (6.67) or more,
NOAA's G3 and above, from GFZ Potsdam's Kp in Noisefloor's history file. Windows that start within 24 hours of each other are
one storm, and the storm, not the window, is the unit of the test.

**Country drops.** IODA's country events on BGP or active probing, the two signals BO-IND-1 rests on, merged where
they overlap in one country, lasting 30 minutes or more. IODA's events carry no percentage, so these are IODA's own
flags, not Blackout's 25% line. A drop counts when it starts inside a storm's G3+ windows.

**Chance.** The same UTC hours 7, 14, 21 and 28 days before and after each storm (same weekday, same hour), leaving out
any shifted window set that touches a Kp of 5- (4.67) or more, or falls outside the span. The expected count is the mean over a
storm's own controls, summed over the storms. A storm with fewer than two controls is left out and counted.

**Test.** For each storm, one of its own window sets (the storm's or a control's) is drawn at random, 20,000 times; the
share of draws at least as far from the expected count as the observed one is p, two-sided.

**Two primary results**, each read at p < 0.025:

1. all countries;
2. high-latitude countries: those whose centre lies at 50 degrees geomagnetic latitude or more, north or south (centred
   dipole, pole at 80.8 N 72.8 W), the latitude NOAA's G3 text names for aurora.

IODA bursts (20 or more countries starting in the same half hour on one signal) are IODA's own collection faults, and are
left out as in the daily series. Because a planet-wide effect would look like one, both results are also given with
bursts left in.

**Also given, as description only:** G4 and above, and drops that overlap a storm's windows without starting in them.

**Satellite provider reports.** Every incident in Viasat's maritime and aviation status history, by its first update, against
the share of the feed's own span that was G3 or higher. With fewer than 5 expected, the count is given and nothing is
concluded. Starlink's status page lists no dated incidents after April 2022 and is not used.

**What each answer would mean.** No difference: a storm beside an outage is what chance gives. More than chance: the two
coincide more often than chance, which is still not a cause for any one outage. Fewer: the same caution.

## Result

Counted on 18 December 2026 with `tools/swx_base_rate.py report`, by the rule above as it was written. IODA's country
events were read on 16 and 18 December 2026; Kp and Viasat's history on 18 December 2026.

**Neither primary result differs from chance.** In all countries 130 drops started inside G3 or higher windows where
the controls give 152.3 (p = 0.2274). In high-latitude countries it was 6 where the controls give 11.4 (p = 0.5608).
Both counts are below the expected one and inside the range chance gives, so by the rule a storm beside an outage is
what chance gives.

**What was counted.** 1,751 days, each with Kp. 33 storms of G3 or higher on 43 days, 99 three-hour windows in all;
12 of the storms reached G4. No storm was left out for want of controls. 21,150 country drops with IODA's bursts left
out and 27,247 with them left in; 1,092 of the 21,150 were in the 28 high-latitude countries and territories (AQ, AX,
BE, BY, CA, DE, DK, EE, FI, FO, GB, GG, GL, HM, IE, IM, IS, JE, LT, LU, LV, NL, NO, PL, PM, RU, SE, TF).

| Count | Storms | Left out | Windows | Drops in storms | Expected by chance | Ratio | Middle 95% of draws | p | Storms with a drop |
|---|---|---|---|---|---|---|---|---|---|
| Primary 1: all countries | 33 | 0 | 99 | 130 | 152.3 | 0.85 | 118 to 187 | 0.2274 | 28 |
| Primary 2: high-latitude countries | 33 | 0 | 99 | 6 | 11.4 | 0.53 | 2 to 24 | 0.5608 | 4 |
| Bursts left in: all countries | 33 | 0 | 99 | 226 | 180.7 | 1.25 | 124 to 287 | 0.2741 | 28 |
| Bursts left in: high-latitude | 33 | 0 | 99 | 7 | 13.1 | 0.54 | 2 to 26 | 0.4698 | 5 |
| G4 and above: all countries | 12 | 0 | 35 | 39 | 55.0 | 0.71 | 40 to 70 | 0.036 | 11 |
| G4 and above: high-latitude | 12 | 0 | 35 | 1 | 5.8 | 0.17 | 0 to 15 | 0.5469 | 1 |
| Overlapping drops: all countries | 33 | 0 | 99 | 414 | 466.4 | 0.89 | 396 to 528 | 0.1358 | 31 |
| Overlapping drops: high-latitude | 33 | 0 | 99 | 29 | 30.9 | 0.94 | 18 to 47 | 0.87 | 18 |

"Expected by chance" is the mean over each storm's own controls, summed. "Middle 95% of draws" is the range that holds
the middle 95% of the 20,000 random draws. Only the first two rows are tests; the rest are description.

The five storms with the most drops in each count:

| Count | Storm's first window (UTC), drops in it, mean of its controls |
|---|---|
| Primary 1: all countries | 2024-05-10 15:00, 13, 17.5; 2023-04-23 18:00, 12, 17.0; 2023-02-27 06:00, 12, 7.6; 2023-03-23 12:00, 10, 13.0; 2024-10-08 00:00, 10, 4.0 |
| Primary 2: high-latitude countries | 2024-05-02 15:00, 2, 1.4; 2024-04-19 18:00, 2, 1.0; 2024-03-24 15:00, 1, 1.4; 2024-10-08 00:00, 1, 0.0; 2024-05-10 15:00, 0, 5.0 |
| Bursts left in: all countries | 2025-11-06 03:00, 66, 1.2; 2023-04-23 18:00, 47, 17.3; 2024-05-10 15:00, 13, 17.5; 2023-02-27 06:00, 12, 15.9; 2023-03-23 12:00, 10, 13.0 |
| Bursts left in: high-latitude | 2024-05-02 15:00, 2, 1.4; 2024-04-19 18:00, 2, 1.0; 2024-03-24 15:00, 1, 1.4; 2024-10-08 00:00, 1, 0.0; 2023-04-23 18:00, 1, 0.0 |
| G4 and above: all countries | 2024-05-10 15:00, 13, 16.0; 2024-10-10 15:00, 5, 8.1; 2023-04-23 18:00, 4, 6.7; 2023-03-24 03:00, 4, 3.5; 2025-11-12 00:00, 3, 5.9 |
| G4 and above: high-latitude | 2024-03-24 15:00, 1, 1.0; 2024-05-10 15:00, 0, 4.5; 2026-01-19 18:00, 0, 0.1; 2025-01-01 15:00, 0, 0.1; 2025-11-12 00:00, 0, 0.0 |
| Overlapping drops: all countries | 2024-10-08 00:00, 32, 20.7; 2023-02-27 06:00, 30, 19.8; 2025-11-12 00:00, 25, 14.4; 2024-10-10 15:00, 23, 24.0; 2024-09-12 09:00, 23, 21.1 |
| Overlapping drops: high-latitude | 2024-05-02 15:00, 3, 2.0; 2024-04-19 18:00, 3, 2.0; 2026-03-22 15:00, 2, 2.3; 2024-03-24 15:00, 2, 2.3; 2026-03-21 00:00, 2, 1.6 |

**Reading the other rows.**

- With bursts left in, the all-countries count rises to 226 against 180.7 expected (p = 0.2741), still inside chance.
  Two bursts started inside storm windows and account for the rise: 35 countries on BGP in the half hour from
  21:00 UTC on 23 April 2023, and 63 in the half hour from 04:30 UTC on 6 November 2025. IODA's events held 170
  bursts in the whole span and G3 or higher windows are 0.7% of its hours, so one or two bursts in storm windows is
  what their share of the time gives. The figures in this paragraph after its first sentence were looked up after
  the count and are not part of the rule.
- At G4 and above, all countries had 39 drops against 55.0 expected (p = 0.036): fewer than chance, one under the
  range of the draws (40 to 70). It is one of six descriptive counts, not a test, and it points away from storms
  bringing more drops.
- Counting drops that overlap a storm's windows without starting in them changes nothing: 414 against 466.4
  (p = 0.1358) in all countries, 29 against 30.9 (p = 0.87) at high latitude.

**Satellite provider reports.** Viasat's history held 23 dated incidents, the first on 17 November 2025. 0.67% of the
three-hour windows since then were G3 or higher, which gives 0.15 incidents expected in one; 0 were. With fewer than 5
expected, nothing is concluded.

**What this does not show.** The high-latitude count is small: chance alone gives anything from 2 to 24 drops, so
only an excess of more than about twice the expected count would have shown. The span holds 33 storms, 12 of them G4
or higher, so it says little about the rare largest ones. Kp is one planet-wide figure for three hours and IODA's
flags are for whole countries, so a short or local effect inside a country would not appear here. And a count over
all storms is no finding about any one outage, in either direction.
