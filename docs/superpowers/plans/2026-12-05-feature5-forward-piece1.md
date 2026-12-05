# Feature 5 piece 1: daily forward observation (evening job, saved records, checks)

**Spec:** `docs/superpowers/specs/2026-12-05-feature5-daily-observation-design.md` (sections 3-7, 10).
**Owner approval:** 5 Dec 2026 (IST): design, four proposals, six tables, late days labelled `reconstructed`,
the same 49 stocks as the test run.
**Constraints:** no frozen file, trading, sizing or limit change; job off by default; writes only `sim_*` tables.

1. Migration `forward01` (after `brainhz01`) and models: `sim_forward_runs`, `sim_inputs`, `sim_decisions`,
   `sim_job_days`, `sim_checks`, `sim_reviews` (reviews are used by the Journal screen; created now so
   production migrates once).
2. `simulation/forward_store.py`: reads and writes of those tables.
3. `store.py`: forward runs accept `reconstructed` (late days); a forward day may pass only its new Brain day.
4. `simulation/forward.py`: start, process_day (inputs, decisions, rebuild, Brain, checks), run_pending, CLI.
5. Job `paper_forward_daily`, 23:00 IST weekdays, only when `PAPER_FORWARD_ENABLED`.
6. Tests: day-by-day equals one historical run; retry adds nothing; incomplete inputs; Brain failure; late
   label; corrected candle changes nothing stored. Then a local replay with the real Brain.
