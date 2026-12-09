# Load test: 100 concurrent synthetic users (#349)

Local only. Nothing here touched production, a real broker or any real account. Run on 8 Dec 2026 (IST) on a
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

## Results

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
