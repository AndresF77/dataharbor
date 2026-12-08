# Week 12 progress — Setup, demo and runbook

| Day | Task | Status | Evidence |
|---|---|---|---|
| D78 | Acceptance cases and ADR | Done | Acceptance cases below; no new decision, so no ADR |
| D79 | Core data schema and migration | Not needed | No schema change |
| D80 | API endpoint and validation | Not needed | The demo uses existing endpoints only |
| D81 | UI workflow with error states | Not started | Summaries and backfills still have no web screens |
| D82 | Unit and integration tests | Done | `scripts/demo.py` checks 16 outcomes end to end; CI job `demo` runs it twice |
| D83 | Observability and security checks | Done | The demo never prints tokens; the CI job fails if a seeded token appears in the API log; `docs/runbook.md` |
| D84 | Demo, regressions and next risks | Done | [docs/demo.md](../demo.md) with real output; notes below |

## Acceptance cases

| ID | Given | When | Then |
|---|---|---|---|
| AC-12.1 | A freshly seeded API on SQLite with the in-memory object store | `scripts/demo.py --token <engineer> --dbt-manifest …` runs | every step passes and the script exits 0 |
| AC-12.2 | The clean fixture date 2026-02-23 | the worker ingests it and the quality rules run | the run succeeds and both files pass every rule |
| AC-12.3 | The defect date 2026-02-27 (orders `amount` renamed) | the worker ingests it | the orders contract refuses the file, nothing is landed for that task, the run fails and opens or joins an incident |
| AC-12.4 | An imported dbt manifest | lineage downstream of `raw_orders` is read | `stg_orders` and `daily_revenue` are listed |
| AC-12.5 | The incident | a summary is drafted and accepted | every statement cites existing evidence and the summary is `accepted` |
| AC-12.6 | A backfill preview of the failed date | it is started with its `plan_sha256` and the worker runs it twice with the corrected files | the date succeeds once, the second run reports `already_finished`, the corrected orders file is stored exactly once |
| AC-12.7 | The demo already ran on this database | it runs again | it still passes (new incident number, new backfill, landed files recognised as duplicates) |
| AC-12.8 | A viewer token, or an API that isn't running | the demo starts | it stops with exit code 1 and a one-line reason, before changing anything |
| AC-12.9 | The demo ran in CI | the API log is searched for every seeded token | none is found |

## Evidence

- Local run on a fresh SQLite database (API on uvicorn, worker and fixtures
  from the same virtual environment, manifest from `dbt parse`): all checks
  passed; a second and third run on the same database passed too.
- The CI `demo` job's steps replayed in a clean copy of the repository:
  two runs pass, no token in the API log. `actionlint` clean; `ruff check .`
  and `mypy` (now including `scripts/`) clean.

## Notes

- Next risks: summaries and backfills have API-only workflows (no web
  screens); the demo doesn't load the warehouse or run `dbt build`, which
  need PostgreSQL; no hosted summary model is wired in; there is no token
  revocation endpoint; the Compose stack and the CI run itself haven't been
  observed from this environment (no Docker).
