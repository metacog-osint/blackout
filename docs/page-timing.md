# Page timing

Measured 24 Dec 2026 against https://blackout.theintelligence.company/ in clean headless Chrome (Playwright, 1280x900,
device scale factor 2.5, fresh browser context per run, three runs, 3 s idle after load). A MessageChannel
heartbeat summed main-thread blocks longer than 50 ms.

| Run | Load event (ms) | DOMContentLoaded (ms) | First contentful paint (ms) | Transfer (KB) | Requests | Main-thread blocked (ms) |
|-----|-----------------|-----------------------|-----------------------------|---------------|----------|--------------------------|
| 1   | 466             | 454                   | 1592                        | 690           | 29       | 1468                     |
| 2   | 469             | 461                   | 408                         | 690           | 29       | 1028                     |
| 3   | 366             | 359                   | 340                         | 690           | 29       | 617                      |

The first run's first contentful paint includes a cold connection. Main-thread blocking comes mostly from building
the tabs and tables from the snapshot after load.
