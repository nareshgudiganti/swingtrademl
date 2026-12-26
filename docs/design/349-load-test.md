# Load test: 100 concurrent synthetic users (#349)

Local only. Nothing here touched production, a real broker or any real account. First run on 8 Dec 2026 (IST) on a
developer laptop: one API process (uvicorn, 1 worker, default pool 10 + 20 overflow) on port 8013, Postgres in
the local Docker container, a scratch database `swing_trade_ml_dev349_test` seeded with fictional data. No
code in the app was changed.

## How to run it

```
cd backend
PYTHONPATH=src python scripts/load_test_349.py seed                      # once: fictional users, 40 stocks, prices
PYTHONPATH=src python scripts/load_test_349.py serve --port 8013         # the API, own process
PYTHONPATH=src python scripts/load_test_349.py run --base-url http://127.0.0.1:8013 --server-pid <pid> \n    --users 100 --duration 90 --ramp 20      # the recorded run (the script's own default is 120 s)
```

**Run the load only against the server started by this script's own `serve` command** (a dev port, scratch
database). The paper-mode check reads `/api/v1/status` from whatever local server answers on the URL, so it
proves nothing about a server you started some other way, for example the everyday dev stack on port 8000
(which the script also refuses by port).

Guards (tested in `tests/test_load_test_349_guard.py`): the base URL must be http on localhost, 127.0.0.1 or
::1 and never ports 8000 or 5173 (the owner's everyday stack); the database must be a local `_test` database;
`TRADING_MODE` is forced to paper and the script refuses to start load unless `GET /api/v1/status` says
`trading_mode == "paper"` and `live_trading_enabled == false`. There is no order route in the traffic.

## Traffic, ramp, targets

- 100 users: 1 owner, 79 members (plan Pro), 20 testers. Users start evenly over a 20 s ramp, then loop for
  90 s in total (`--duration 90`; the script's default is 120 s) with 0.5 to 2.0 s of think time.
- Mix by weight: Today 25, Discover 20, Stock page 25, Watchlist 15 (11 reads, 4 add/remove), Portfolio 10,
  Reports 5. Only watchlist add and remove write, each user on their own list.
- Before the load, each role asks every read once; what answers 200 forms that role's pool. Members, for
  example, are not allowed into the beginner screens, `/market/session`, `/status` or the portfolio, so they
  mostly see `signals`, `market-data/regime` and their own watchlist. `brain/runs/latest` has no run in the
  scratch data (404), so it is left out.
- Targets (recorded, not enforced): p95 under 1.0 s, p99 under 2.5 s, errors under 1 %, no 5xx, steady memory.

## Re-run of 26 Dec 2026 (V2-M08-T04): speed and data separation

Same laptop and method, current code (main `5f0f0716`), fictional data in a fresh scratch database
(`LT349_DB=swing_trade_ml_<name>_test`, then `seed`). One API process. The 8 Dec results further down are kept as
the baseline; the cause found then (blocking reads on the event loop) was fixed in #824.

| Users | Pool (kept + extra) | Requests | p50 | p95 | p99 | No answer in 30 s | Targets |
|---|---|---|---|---|---|---|---|
| 10 | 10 + 20 | 216 | 43 ms | 132 ms | 164 ms | 0 | met |
| 25 | 10 + 20 | 514 | 44 ms | 462 ms | 967 ms | 0 | met |
| 100, run 1 | 10 + 20 | 2107 | 649 ms | 1.62 s | 2.13 s | 0 | p95 missed |
| 100, run 2 | 10 + 20 | 750 | 1.64 s | 30 s | 30 s | 81 (10.8 %) | missed |
| 100, run 3 | 10 + 20 | 546 | 2.06 s | 30 s | 30 s | 100 (18.3 %) | missed |
| 100, run 4 (with stall watcher) | 10 + 20 | 495 | 1.99 s | 30 s | 30 s | 98 (19.8 %) | missed |
| 100 | 45 + 0 | 1847 | 841 ms | 2.11 s | 3.78 s | 0 | p95, p99 missed |
| 100 | 10 + 35 | 2163 | 560 ms | 1.47 s | 2.16 s | 3 dropped connections, not explained | p95 missed |

10 users ran for 30 s with a 5 s ramp, as did 25; 100 users ran for 40 to 45 s with an 8 to 10 s ramp. No run gave a
5xx. API memory stayed between 313 and 338 MB.

**Data separation: no answer in any run carried another account's data.** Each fictional user's watchlist holds a
price unique to that user; the script checks every personal answer for other users' prices and exits with an error
if it finds one. `tests/test_v2_m08_t04_cache_isolation.py` covers the caches every user shares.

### Main finding: the app could lock itself up (fixed, see below)

At 100 users with the default pool, 3 of the 4 runs above froze, and so did one on 24 Dec (100 of 901 requests got no
answer). Run 4 had a stall watcher, which recorded the same state in each of its six snapshots over 7 seconds: 40 of 40
worker threads busy, 60 requests queued for a thread, 30 of 30 database connections checked out, and the threads
waiting for a connection (38 of them in `api/deps.py` `_user_from_bearer`, the sign-in check). Runs 2 and 3 had no
watcher; they show the same pattern of about one timeout per user.

That is a deadlock. A request takes a connection during the sign-in check and keeps it until it has answered, but
gives its thread back between steps. When 30 requests hold every connection and wait for a thread, and new requests
hold every thread and wait for a connection, nothing can move until the 30 s pool timeout.

- It needs enough requests at once; it was not seen at 10 or 25 users.
- A larger pool did not freeze in 2 runs, but only makes the freeze less likely: the number of requests holding a
  connection is not limited by anything.
- The dependable fix is to admit no more requests at a time than there are connections, so extra ones wait before
  taking anything. A short pool timeout would shorten any freeze that remains. Both change the app and need the
  owner's approval.

Without a freeze, 100 users keep the single API process at about 104 % of one core. That, not the pool, is then the
limit, so meeting p95 under 1 s at 100 users would need more than one process or cheaper requests.

### The fix, measured the same evening

`api/request_gate.py` lets in only 20 requests at a time on the default pool (two thirds of the connections, because
some requests need a second one). The others wait without holding anything; after 10 s they get a 503 that asks them
to retry. `/health` never waits. Waiting for a connection, or opening one, now also stops after 10 s.

| Users | Requests | p50 | p95 | p99 | No answer | Most connections open |
|---|---|---|---|---|---|---|
| 100, run 1 | 1345 | 1.18 s | 5.12 s | 9.07 s | 0 | 24 |
| 100, run 2 | 1100 | 1.95 s | 6.90 s | 10.05 s | 0 | 24 |
| 100, run 3 | 1484 | 1.53 s | 2.69 s | 4.38 s | 1 dropped connection, not explained | 24 |
| 25 | 510 | 69 ms | 398 ms | 712 ms | 0 | 15 |

No run froze and no request was refused. A run of the old code minutes earlier froze (107 of 504 requests got no
answer). **100 users are now served, but still too slowly for the targets:** the one API process is at about 90 to
100 % of a core. The laptop was busier than in the runs above, so do not compare their speeds directly.

### Limits of the re-run

- One busy laptop runs the client, the API and the database; timings vary between runs. The deadlock does not
  depend on speed, but how often it happens does.
- New database connections through the name `localhost` sometimes hung for 30 s on Windows with Docker, also
  without the app, so the script now uses `127.0.0.1`. The main database engine sets no `connect_timeout`.
- Scratch data is small (40 stocks, no brain run). Production's own pool setting was not checked.

## Results of 8 Dec 2026 (baseline)

The rows were run for different lengths on purpose (the smaller ones only to find where it breaks), so compare
latency and errors, not request counts: 1 user 25 s, 10 users 40 s with an 8 s ramp, 25 users 40 s with an 8 s
ramp, 100 users 90 s with a 20 s ramp. The wall-clock time is a few seconds longer than `--duration` because the
last requests finish after the stop time.

| Users | Duration | Requests | Throughput | p50 | p95 | p99 | Errors | API CPU (one core = 100 %) |
|---|---|---|---|---|---|---|---|---|
| 1 (owner only) | 25 s | 19 | 0.6 /s | 62 ms | 119 ms | 152 ms | 0 % | 3 % |
| 10 | 40 s | 220 | 5.0 /s | 172 ms | 1.76 s | 2.4 s | 0 % | 19 % |
| 25 | 40 s | 342 | 8.0 /s | 491 ms | 6.7 s | 8.3 s | 0 % | 37 % |
| **100** | **90 s** | **562** | **5.2 /s** | **3.0 s** | **30 s (timeout)** | **30 s** | **82 %** | **4 %** |

At 100 users 463 of 562 requests got no answer inside the 30 s client timeout (0 were 5xx). Only 35 of 182
Discover and 39 of 192 Today requests were answered. Memory of the API process stayed between 70 and 310 MB
with no steady climb (the sampled working set also shrinks, so treat it as rough). The database container
showed CPU 9 % (10 users), 21 % (25 users) and a 196 % reading at the end of the 100-user run. Database
connections peaked at 32, which is the pool limit (10 + 20 overflow) plus two.

**Targets: met at 1 user; p95 missed from 10 users; at 100 users the system does not serve the load.**

## Bottleneck found (reported, not fixed)

The server does not run out of CPU: at 25 users it used 37 % of one core and at 100 users about 4 % while
82 % of requests timed out. Latency grows much faster than the number of users, and throughput stops at
about 5 to 8 requests a second. The first 100-user attempt (before the final run) left the API unable to
answer even `/health` for 20 s, and 30 database connections stood "idle in transaction" at once. It recovered
only after the load stopped.

Most likely cause (consistent with the evidence, not profiled): the authentication and plan dependencies are
`async def` functions that run blocking database calls directly on the event loop:

- `backend/src/swing_trade_ml/api/deps.py:101` `async def get_principal` (reads the user from the database)
- `backend/src/swing_trade_ml/api/deps.py:163` `async def get_plan_access` (reads the plan tables)

Every request goes through them, so under concurrency the single event loop is serialised on database waits
and everything else queues behind it, including requests that already hold a pooled connection. Worth trying
first when someone optimises: make those two dependencies plain `def` (they then run in the thread pool), then
re-run this test; after that look at the pool size (`DB_POOL_SIZE` 10, `DB_MAX_OVERFLOW` 20) and at running
more than one worker.

## Limits of this run

- Scratch data is small (40 stocks, 12 signals, no brain run), so heavier real data would be slower.
- One laptop shares CPU between the client, the API and the database.
- Resource numbers come from PowerShell and `docker stats`; they are rough.
- Roles use plan "Pro" for members; free-plan members would reach even less.
