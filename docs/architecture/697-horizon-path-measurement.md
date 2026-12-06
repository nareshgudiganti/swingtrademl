# #697: measuring time and memory of the switched-on horizon path

The script `backend/scripts/measure_horizon_path.py` is **not on main** (the model-activation safety check blocks any script that marks models active; owner decision 6 Dec 2026). It is kept on branch `feat/697-verify` (commit d823a399) and runs the multi-horizon path (the code that only runs with
`BRAIN_MULTI_HORIZON` on) over synthetic stocks, candles and model files, and reports wall time and memory
per stage. It exists because the L4 memory use and the per-model release (L2) were never measured.

## What it runs

| Stage | Code | What it does |
|---|---|---|
| L2 scores | `brain/horizon_scores.score` via `DatedReader.horizon_scores` | scores every stock with its own model for each of 5, 10 and 15 sessions, one model loaded at a time |
| L4 rebuild | `brain/horizon_memory.rebuild_from_reader` | the nightly rebuild of per-horizon similar past cases |
| L4 attach | `brain/horizon_memory.attach` | similar-case recall and stock profile for every stock and horizon (L2's part is excluded) |
| L3 grading | `brain/horizon_outcomes.grade_pending` | grades synthetic per-horizon records whose results are known |

Reported per stage: wall time; peak Python memory (`tracemalloc`); process memory (RSS) before, after and peak
(sampled every 20 ms). For L2, per model: file size, RSS before load, after load, just before release and after
release (`clear_cache` plus `gc.collect`), and the share that came back.

## How to run

Docker Postgres must be up. From `backend/`, point `DATABASE_URL` at a throwaway local database whose name ends
in `_test` (create it first, for example `CREATE DATABASE swing_trade_ml_horizon_test`):

```
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5433/swing_trade_ml_horizon_test \
  python scripts/measure_horizon_path.py --stocks 200 --days 600 --models-per-horizon 4 --model-mb 5 --runs 20 \
  --json out.json
```

Options: `--stocks` universe size; `--days` sessions of candles; `--models-per-horizon` (the stocks are split
between them; each stock has exactly one model per horizon); `--model-mb` size of each model file; `--runs`
synthetic nightly runs graded in L3; `--no-tracemalloc` (faster; time and RSS only); `--keep` (leave the
synthetic rows); `--json PATH`.

## Safety

It refuses to start (and prints no URL) unless `DATABASE_URL` is set, is a PostgreSQL URL on localhost, has no
query parameters, no `PG*` routing variable is set, and the database name ends in `_test`. It never reads `.env`.
It creates missing tables, writes only rows named `ZSYN*` and its own model files in a temporary folder, and
removes them at the end. Its refusal tests are on the same branch.

## How to read the numbers

- Models, candles and records are synthetic. Model files are random forests padded to `--model-mb`; a real
  LightGBM or gradient-boosting file will load and score differently. Scale `--stocks` and `--model-mb` to the
  universe and files you want to size, and repeat on the target machine (the droplet has 4 GB).
- RSS is the number to trust. `tracemalloc` sees Python and numpy allocations, not all native ones.
- Memory freed by Python is often not returned to the operating system, so a low "released" share does not by
  itself mean a leak; watch whether peak RSS keeps rising model after model.
- One run, one machine: no statistics. Not a production measurement.

## First run (6 Dec 2026, IST), synthetic

200 stocks, 600 sessions (120,000 candles), 12 model files of 4.98 MB (4 per horizon, 50 stocks each), 12,000
per-horizon records over 20 runs. Windows 11 laptop, local Postgres in Docker, Python 3.12. Setup took 43 s.

| Stage | Wall time | RSS before | RSS peak | RSS after | Peak Python memory (tracemalloc run) |
|---|---|---|---|---|---|
| L2 scores (600 scores) | 138 s | 243 MB | 258 MB | 223 MB | 54 MB |
| L4 nightly rebuild (234,600 cases) | 88 s | 223 MB | 453 MB | 326 MB | 275 MB |
| L4 attach (600 recalls and profiles) | 38 s | 314 MB | 449 MB | 279 MB | 195 MB |
| L3 grading (12,000 records) | 71 s | 272 MB | 290 MB | 274 MB | 102 MB |

Wall time and RSS are from a run without tracemalloc. The tracemalloc column is from a separate run with it on,
which is slower (L2 236 s, rebuild 259 s, attach 101 s, grading 154 s), so do not read times from that run.
RSS peaks in that run are invalid (a sampler bug, since fixed).

Per-model release (L2): each 4.98 MB file added about 6 to 7 MB of RSS while its stocks were scored, and
`clear_cache` plus `gc.collect` gave back 6.6 to 7.0 MB each time (12 of 12). RSS did not climb from model to
model: it stayed within 223 to 250 MB across all 12 models.

What this suggests, with the caveats above: at this size the largest step is the nightly L4 rebuild, about
230 MB over its starting point for 200 stocks (the per-horizon cases for all stocks are built in memory before
they are written), and the attach stage reaches about the same peak. On a 4 GB droplet shared with the app, the
database and the worker, that is something to check against the real universe before the switch is turned on.
The scoring stage itself is gentle on memory but slow (about 0.23 s per score here).
