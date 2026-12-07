# 0004. Backfills start as stored, reviewable previews

- **Status:** Accepted
- **Date:** 2026-12-07

## Context

Week 9 adds backfills: re-running a pipeline for past business dates after a
fix (a re-delivered source file, a corrected transformation). A backfill is
easy to get wrong: it can run dates that are already fine, collide with a
run still in progress, or rewrite datasets nobody expected. The platform's
invariants say backfills are partition-bounded and idempotent, and that
jobs are only triggered by an authorised action.

Each load is already keyed by source and business date and replaces that
date's rows ([ADR 0001](0001-local-data-platform-and-fixtures.md)), and every
run is recorded with a stable ID ([ADR 0002](0002-airflow-run-tracking.md)).
What is missing is a step where a person sees what a backfill would do
before anything runs.

## Decision

- A backfill begins as a **preview** (`POST …/backfills/preview`, engineer
  role) that runs nothing. It is computed from the recorded run history and
  stored in `backfill_requests` as `BF-<n>` (per-workspace number under the
  workspace row lock), so the plan someone reviewed can be read back.
- Partitions are business dates: an inclusive range of at most 92 dates,
  none in the future (UTC).
- Per date: a run still in progress **blocks** the date; otherwise the run
  that finished last decides — never run or failed → `run`, succeeded →
  `skip` unless `rerun_succeeded` is asked for. Finish times are set by the
  API, so "finished last" is well defined even when two runs start within
  the same second.
- Impact comes from observed facts only: datasets the pipeline's runs have
  reported writing, plus their downstream datasets in the current lineage
  import. When either is missing, the preview says so (`no_written_datasets`,
  `no_lineage`) instead of guessing.
- `plan_sha256` digests the per-date decisions and deciding run ids. The
  run step will recompute the plan and compare digests, so a backfill never
  runs a plan that no longer matches what was reviewed.
- An optional `Idempotency-Key` (per user) makes retried previews return the
  stored row; reusing a key for a different request is a `409`.

## Consequences

- Previews pile up as history; they are cheap rows with a bounded plan
  (≤ 92 entries) and are listed newest first.
- The free-text `reason` is stored but never logged.
- A preview is a snapshot: it is not refreshed when runs change. A stale
  preview is detected by its digest, not updated in place.
- Starting (added with migration `0013`): `POST …/backfills/{id}/start`
  takes the reviewed `plan_sha256`, recomputes the plan under a lock on the
  pipeline row and refuses (`plan_changed`) if the digest moved. Otherwise it
  creates one `backfill` run per `run` date with the run id
  `backfill__BF-<n>__<date>`, links them in `backfill_runs` and sets the
  status to `started`, in one transaction. The worker starts those run ids
  again, which returns the existing runs, so repeating a start or a worker
  never runs a date twice. There is no separate approval step: the
  engineer who starts the backfill is the reviewer.
