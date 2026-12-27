# Observatory and paper-portfolio scale test (V2-M05-T04, TM-069)

Local only: made-up data, a scratch database, paper mode. Nothing touched production, a real broker or a real account.
Design, tiers and budgets: `docs/ai/v2-tracker/audits/V2-M05-T03.md` (owner approved, 26 Dec 2026). Run on 27 Dec 2026 (IST).

## Result in short

- **Tier B0 + P1 misses its budgets.** 24 of 33 request types met their budget in the one-at-a-time test; **9 missed it.**
- **The slowest is the Brain evidence pack:** 20 to 49 s (p95) against a budget of 5 s, with one person using the app.
- **The database is not the main cost.** For the six slow requests checked, SQL took 3 to 24 % of the time; the rest is the
  app's own work after the rows arrive.
- **No request failed in the page mix**, but with 3 or more sessions some heavy answers came back without their figures
  because a statement reached the 5 s limit: 30 of 826 requests (none with 1 session). The budget is 0.
- Memory and database connections stayed within budget in the 15-minute soak.
- **Larger tiers (B1, B2, P2, P3) were not run:** the protocol stops at the first tier that breaches a hard budget. So this
  test says nothing yet about how the times grow with more data.

## What was run

| | |
|---|---|
| Code | `9ce8e32c`: main `c301bcc1` plus this test script |
| Data | seed 20261226: 250 sessions x 305 stocks (B0) and 100 portfolios x 250 sessions (P1); 6,250 Brain runs, 106,250 decisions, 80,768 portfolio days |
| Size | 0.48 GB, seeded in 247 s; content hash `9837933598b7ab84` |
| Server | one API process, scheduler off, on the owner's laptop; Postgres in Docker |
| Order | 3 sweeps, then 1, 3 and 6 sessions for 5 minutes each, then 3 sessions for 15 minutes, then query plans |

"Light" budget: p95 under 1.0 s and p99 under 2.5 s, missed when over in 2 of 3 sweeps. "Heavy" budget: p95 under 5.0 s,
missed when over once. "Other" requests are not classed in the design and are judged against the heavy budget.

Each sweep asks up to 50 times per request type but stops a slow one after 45 s, with at least 3 answers. For the slowest
requests p95 is therefore simply the slowest of 3 to 9 answers.

## Sweeps: one request at a time

Median of three sweeps; the lowest and highest p95 are in brackets.

| Request | Tier | Budget group | p50 ms | p95 ms (spread) | p99 ms | KB | Requests | Result |
|---|---|---|---|---|---|---|---|---|
| brain days 30 | B0 | light | 60 | 119 (68-201) | 137 | 52 | 50+50+50 | met |
| brain days 7 | B0 | light | 46 | 81 (52-181) | 99 | 12 | 50+50+50 | met |
| brain days 92 | B0 | light | 123 | 168 (110-379) | 280 | 150 | 50+50+50 | met |
| brain effectiveness | B0 | other | 23 | 35 (13-62) | 45 | 2 | 50+50+50 | met |
| brain evidence pack | B0 | heavy | 35587 | 43223 (20167-48754) | 43223 | 23 | 3+3+3 | missed (3 of 3 repeats over) |
| brain evidence report | B0 | other | 224 | 342 (217-897) | 374 | 1 | 50+50+50 | met |
| brain forward gate | B0 | other | 10186 | 11879 (5727-32922) | 11879 | 0 | 3+9+5 | missed (3 of 3 repeats over) |
| brain learning 92 | B0 | other | 74 | 98 (74-104) | 122 | 1 | 50+50+50 | met |
| brain one stock | B0 | light | 31 | 38 (36-67) | 50 | 5 | 50+50+50 | met |
| brain outcomes 30 | B0 | heavy | 5612 | 7195 (2719-13633) | 7195 | 4 | 7+19+8 | missed (2 of 3 repeats over) |
| brain outcomes 7 | B0 | heavy | 734 | 1565 (735-2490) | 1803 | 3 | 31+50+50 | met |
| brain outcomes 92 | B0 | heavy | 12074 | 16941 (8022-22866) | 16941 | 4 | 4+7+3 | missed (3 of 3 repeats over) |
| brain run | B0 | light | 44 | 72 (44-150) | 88 | 16 | 50+50+50 | met |
| brain runs of a day | B0 | light | 46 | 61 (38-91) | 69 | 6 | 50+50+50 | met |
| brain score bands 92 | B0 | other | 124 | 397 (269-993) | 591 | 3 | 50+50+50 | met |
| brain stocks, 500 | B0 | light | 108 | 173 (141-175) | 283 | 207 | 50+50+50 | met |
| brain stocks, first page | B0 | light | 60 | 76 (41-89) | 90 | 69 | 50+50+50 | met |
| brain stocks, last page | B0 | light | 53 | 67 (33-129) | 74 | 32 | 50+50+50 | met |
| brain stocks, middle page | B0 | light | 58 | 75 (63-194) | 89 | 69 | 50+50+50 | met |
| brain timeline | B0 | other | 204 | 306 (225-522) | 365 | 0 | 50+50+50 | met |
| forward checks | P1 | light | 211 | 327 (226-566) | 1098 | 64 | 50+50+50 | met |
| forward days | P1 | light | 138 | 187 (187-399) | 810 | 7 | 50+50+50 | met |
| forward one day | P1 | light | 1238 | 2104 (2050-3123) | 3496 | 82 | 26+45+31 | missed (3 of 3 repeats over) |
| forward one position | P1 | light | 2052 | 4066 (2093-4313) | 4132 | 2 | 16+20+33 | missed (3 of 3 repeats over) |
| forward positions | P1 | light | 1770 | 3675 (2377-4565) | 4697 | 708 | 34+22+22 | missed (3 of 3 repeats over) |
| forward runs | P1 | light | 118 | 154 (144-220) | 1050 | 0 | 50+50+50 | met |
| forward today | P1 | light | 1026 | 1933 (1452-2752) | 3060 | 31 | 38+50+31 | missed (3 of 3 repeats over) |
| paper one buy | P1 | light | 176 | 276 (173-392) | 874 | 1 | 50+50+50 | met |
| paper portfolio, brain | P1 | light | 491 | 934 (424-1257) | 1399 | 3021 | 50+50+50 | met |
| paper portfolio, momentum | P1 | light | 271 | 381 (311-455) | 1359 | 486 | 50+50+50 | met |
| paper run, all portfolios | P1 | heavy | 2609 | 3541 (1567-3671) | 3906 | 87 | 17+34+17 | met |
| paper run, one policy | P1 | light | 947 | 1897 (1014-2255) | 2270 | 30 | 33+50+41 | missed (3 of 3 repeats over) |
| paper runs | P1 | light | 146 | 246 (208-377) | 447 | 4 | 50+50+50 | met |

**How far to trust the numbers.** The sweeps differ by 2 to 5 times for some requests. Sweep 1 shared the laptop with other
work (average CPU 57 %, against 36 % for the rest), and small test containers ran during its last 97 seconds. Eight of the
nine misses are over budget in every sweep, including the quietest one, so other work on the laptop does not explain them.
The ninth, outcomes over 30 days, was over in two of three sweeps (2.7, 7.2 and 13.6 s): treat it as borderline.

## Several sessions at once

| Sessions | Minutes | Requests | Failed | Figures missing (5 s limit) | Connections, peak | Memory, peak | Memory slope |
|---|---|---|---|---|---|---|---|
| 1 | 5 | 68 | 0 | 0 | 4 | 617 MB | -12.2 MB/min |
| 3 | 5 | 154 | 0 | 4 | 8 | 618 MB | 7.5 MB/min |
| 6 | 5 | 187 | 0 | 15 | 14 | 638 MB | -3.3 MB/min |
| 3 (soak) | 15 | 485 | 0 | 11 | 11 | 644 MB | 1.3 MB/min |

- **Figures missing:** the answer has status 200 and says "could not be computed". It happened on the evidence pack,
  outcomes over 30 and 92 days, and the forward gate. With 6 sessions, all 8 requests for outcomes over 92 days had it.
- **Heavy work slows light pages.** In the soak, many light requests that took under 0.2 s alone took 1 to 3 s at p95,
  because they wait behind heavy requests in the same process.
- **Ordinary pages stayed usable:** the health check and the trading rules answered in under 1.0 s at p95 throughout. The
  health check failed 3 times in 497 tries in the 3-session runs: the server closed the connection without an answer
  (`RemoteProtocolError`). The reason was not found.
- **Memory:** the budget (under 1 GB, slope under 5 MB/min over the soak) was met. The connection limit was never reached.

## Where the time goes

One request each, on a quiet server:

| Request | Total | In SQL | Statements |
|---|---|---|---|
| brain evidence pack | 35.9 s | 1.2 s | 72 |
| brain outcomes 92 | 12.7 s | 0.6 s | 15 |
| brain forward gate | 9.0 s | 0.4 s | 11 |
| forward one position | 1.5 s | 0.3 s | 110 |
| forward today | 1.1 s | 0.2 s | 44 |
| paper run, one policy | 0.8 s | 0.2 s | 51 |

The slowest single statement took 0.43 s on this quiet server, and Postgres itself needed 0.04 s of that. So a new index is
unlikely to help much. The likely reason a statement reaches 5 s under load is that the busy app process is slow to collect
its rows; this was not proven.

## Findings to turn into tasks

Nothing was changed: this test changes no index, query or code. Each item needs the owner's approval.

1. **Evidence pack, outcomes (30 and 92 days) and forward gate:** 2.7 to 49 s, almost all in the app's own calculation.
   Options: calculate once and store the result, or calculate less per request.
2. **Heavy answers without figures** when 3 or more sessions are active. Fixing item 1 should also remove most of these.
3. **Forward pages** (today, one day, positions, one position) and **the paper run filtered to one policy:** 1.0 to 4.6 s
   against 1.0 s. "One position" sends 110 statements and "today" reads about 31,000 daily marks.
4. **Health check:** 3 dropped connections under load, not explained.

After a fix, run this tier again; go on to B1 and P2 only when it passes.

## Limits of this test

Absolute times on a laptop do not carry over to the production server. The data is made up, so its shape may differ from real
data. The realistic number of simultaneous owner sessions is one or two; 3 and 6 show the behaviour under pressure.

## How to run it again

From `backend`, with `PYTHONPATH=src`: `python scripts/obs_scale_test.py seed --tiers B0,P1`, then `serve`, `run`, `plans` and
`report`. The script refuses anything but a local `_test` database, localhost and paper mode
(`tests/test_obs_scale_test_guard.py`).
