#!/usr/bin/env bash
# Sourced by daily-backup.sh and release.sh (not run on its own): the row counts kept beside a database dump.
#
# write_row_counts CONTAINER DB_USER DB_NAME FILE
#   Counts the rows of the tables restore-drill.sh checks, just BEFORE the dump, and writes "table count" lines to
#   FILE. restore-drill.sh then requires every restored table to hold at least that many rows (tolerance 0).
#   Best effort and bounded: each count runs under `timeout` (COUNT_TIMEOUT seconds, default 60), a count that fails
#   or hangs is left out, and when nothing could be counted no file is written (the drill falls back to the live
#   count). It never returns an error, never prints a query result or a password, and only reads (SELECT count(*)).
# Keep ROW_COUNT_TABLES in step with TABLES in restore-drill.sh.

ROW_COUNT_TABLES="instruments candles positions trades orders signals brain_runs brain_decisions ml_models users portfolio_snapshots"

write_row_counts() {
  local container=$1 user=$2 db=$3 file=$4 tmp t n
  tmp="$file.tmp"
  : >"$tmp" 2>/dev/null || return 0
  for t in $ROW_COUNT_TABLES; do
    n=$(timeout "${COUNT_TIMEOUT:-60}" docker exec "$container" psql -U "$user" -d "$db" -tAc "select count(*) from $t" 2>/dev/null | tr -d ' ' || true)
    case "$n" in ''|*[!0-9]*) ;; *) echo "$t $n" >>"$tmp" 2>/dev/null || true ;; esac
  done
  if [ -s "$tmp" ]; then mv "$tmp" "$file" 2>/dev/null || rm -f "$tmp"; else rm -f "$tmp"; fi
  return 0
}
