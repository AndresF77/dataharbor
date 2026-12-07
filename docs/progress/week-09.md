# Week 09 progress — backfill preview and idempotent execution

| Day | Task | Status | Evidence |
|---|---|---|---|
| D57 | Acceptance cases and ADR | Done | Acceptance cases below; [ADR 0004](../adr/0004-backfill-previews.md) (backfills start as stored previews computed from the run history) |
| D58 | Core data schema and migration | Done | Alembic `0012` `backfill_requests` (per-workspace `number`, `status` CHECK, ordered date range, 1–92 partitions, counts that add up, digest lengths, unique per workspace + user + `idempotency_key`); rollback drops only this table |
| D59 | API endpoint and validation | In progress | `POST …/backfills/preview`, `GET …/backfills`, `GET …/backfills/{id}` ([API README](../../services/api/README.md#backfills)); approval and execution not built yet |
| D60 | UI workflow with error states | Not started | |
| D61 | Unit and integration tests | In progress | `tests/test_backfills.py` (39 cases): every per-date rule, a running retry after a failure, `rerun_succeeded`, digest stability, lineage impact, range/body/key validation, roles and workspace scoping, idempotent replay and key reuse, paging, CHECKs, rollback |
| D62 | Observability and security checks | In progress | Preview log lines carry ids and counts only (test checks the reason never reaches the log); viewers `403`, non-members `404`; previews change no run |
| D63 | Demo, regressions and next risks | Not started | |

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

## Notes

- Verified with SQLite (API suite, 406 tests) and on embedded PostgreSQL 17:
  models match the migrations, the per-date plan through uvicorn, concurrent
  previews (same key → one row; without a key → distinct consecutive
  numbers), count/status CHECKs refuse bad rows, previews change no run,
  `0012` down/up.
- Next: approving a preview and creating `backfill` runs for its `run` dates
  idempotently, refusing if the plan digest no longer matches.
