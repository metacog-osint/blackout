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
