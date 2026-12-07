# Week 09 progress — backfill preview and idempotent execution

| Day | Task | Status | Evidence |
|---|---|---|---|
| D57 | Acceptance cases and ADR | Done | Acceptance cases below; [ADR 0004](../adr/0004-backfill-previews.md) (backfills start as stored previews computed from the run history) |
| D58 | Core data schema and migration | Done | Alembic `0012` `backfill_requests` (per-workspace `number`, `status` CHECK, ordered date range, 1–92 partitions, counts that add up, digest lengths, unique per workspace + user + `idempotency_key`); rollback drops only this table; `0013` adds `started` + `started_at`/`started_by_user_id` (CHECK: started ⇔ start time) and `backfill_runs` (one run per backfill and date, a run in one backfill only), rollback refused once a backfill started |
| D59 | API endpoint and validation | Done | `POST …/backfills/preview`, `GET …/backfills`, `GET …/backfills/{id}`, `POST …/backfills/{id}/start` ([API README](../../services/api/README.md#starting-a-backfill)); worker `python -m dataharbor_worker backfill` runs the started dates |
| D60 | UI workflow with error states | Not started | Backfills have no web screen yet; API and worker only |
| D61 | Unit and integration tests | Done | `tests/test_backfills.py` (39 cases, preview) + `tests/test_backfill_start.py` (20: runs per `run` date only, replay, stale/changed plan with the changed dates, overlapping backfills, nothing to run, taken run id, roles, body validation, orchestrator replay, progress + incident, finished dates skipped next time, logs, CHECKs, `0013` rollback); worker `tests/test_backfill.py` (7: failed dates re-run with corrected files, second run lands nothing, resume after a crash, a date that still fails, unstarted refused, CLI) |
| D62 | Observability and security checks | Done | Preview and start log lines carry ids and counts only (tests check the reason never reaches the log); viewers `403`, non-members `404`; previews change no run; starting needs the reviewed digest and creates nothing if the history moved |
| D63 | Demo, regressions and next risks | Done | Notes below; full API (426) and worker (43) suites pass |

## Acceptance cases

| ID | Given | When | Then |
|---|---|---|---|
| AC-09.1 | `ingest_raw_sources` runs: 03-01 ok, 03-02 failed then retried ok, 03-03 failed, 03-04 running, 03-05 none | an engineer previews 03-01…03-05 | `BF-1`: skip, skip, run (`last_run_failed`), blocked (`run_in_progress`), run (`never_run`); counts 5/2/2/1; warning `blocked_dates`; the open incident `INC-1` is named |
| AC-09.2 | A date whose failed run is being retried | it is previewed | `blocked`, deciding run = the running retry |
| AC-09.3 | The same history | previewed with `rerun_succeeded` | succeeded dates become `run` (`rerun_requested`); `plan_sha256` differs |
| AC-09.4 | Two previews of the same history | their digests are compared | equal; after a new run on one of the dates, a new preview's digest differs |
| AC-09.5 | The pipeline reported writing `raw_orders`, a file is landed for 03-01, the dbt lineage is imported | a preview of 03-01…03-02 | affected: `raw_orders` (0), `stg_orders` (1), `daily_revenue`/`stg_payments` (2); landed files 1 and 0 |
| AC-09.6 | Written datasets but no lineage import | a preview | only the written datasets, warning `no_lineage` |
| AC-09.7 | A reversed range, 93 dates, a date after today, a blank reason, an unknown field, an unknown pipeline | a preview is asked for | `422` (unknown pipeline `404`); exactly 92 dates is accepted |
| AC-09.8 | A viewer, no token, a non-member | they preview | `403`, `401`, `404`; viewers can list and read previews |
| AC-09.9 | A preview sent with `Idempotency-Key` | sent again with the same body after the runs changed | `200`, `Idempotent-Replayed: true`, the stored preview unchanged; another body with that key → `409` `idempotency_key_reused` |
| AC-09.10 | 10 identical previews with one key, 8 previews without (PostgreSQL) | sent at once | one row for the key; 8 consecutive numbers |
| AC-09.11 | Previews exist | listed with `limit`/`cursor`/`pipeline_id` | newest first, pages never repeat, forged cursor `422` |
| AC-09.12 | `BF-1` from AC-09.1 | an engineer starts it with its `plan_sha256` | `started`; two `running` `backfill` runs, `backfill__BF-1__2026-03-03` and `…-05`, nothing for the skipped and blocked dates; `progress` 2/0/0 |
| AC-09.13 | A started backfill | started again with the same digest, or by an admin | `200`, `Idempotent-Replayed: true`, no new run |
| AC-09.14 | A preview whose 03-04 run finished afterwards | it is started | `409` `plan_changed`, `changed_dates` `["2026-03-04"]`, nothing created; a new preview can be started |
| AC-09.15 | Two previews over the same dates | the first is started, then the second | the second is `409` `plan_changed`; each date has one backfill run; on PostgreSQL 8 concurrent starts of two such previews → one started |
| AC-09.16 | A wrong digest, no `run` dates, a run id already used | a start is asked for | `409` `stale_preview` / `nothing_to_run` / `run_id_taken`; nothing created |
| AC-09.17 | Dates 3 and 4 failed on defective files, corrected files delivered | the backfill is started and the worker runs it | both runs succeed under the backfill's run ids; running the worker again lands nothing and changes nothing; after a crash after date 3 it runs only date 4 |
| AC-09.18 | A backfill run fails | the run finishes | `progress` counts it and it joins the pipeline's open incident |

## Notes

- Verified with SQLite (API suite, 406 tests) and on embedded PostgreSQL 17:
  models match the migrations, the per-date plan through uvicorn, concurrent
  previews (same key → one row; without a key → distinct consecutive
  numbers), count/status CHECKs refuse bad rows, previews change no run,
  `0012` down/up.
- Starting checked on embedded PostgreSQL 17 through uvicorn: models match
  the migrations, `0013` keeps every existing CHECK, 8 concurrent starts of
  one backfill → one creates the runs and seven replay, 8 concurrent starts
  of two backfills over the same dates → one started, the other
  `plan_changed`, one backfill run per date, CHECKs and the one-backfill-per-run
  key hold, `0013` rollback refused after a start and down/up on a fresh
  database.
- Next risks: there is no web screen for backfills yet; the Airflow DAG does
  not trigger `backfill` runs by itself (the worker command does); a run that
  never finishes keeps its backfill `running` until someone finishes it.
