# Week 08 progress — failure incident workflow

| Day | Task | Status | Evidence |
|---|---|---|---|
| D50 | Acceptance cases and ADR | Done | Acceptance cases below; [ADR 0003](../adr/0003-incidents-from-failed-runs.md) (the API opens incidents from failed runs, one unresolved incident per pipeline) |
| D51 | Core data schema and migration | Done | Alembic `0011` `incidents` (per-workspace `number`, status CHECKs tied to `acknowledged_at`/`resolved_at`, `failure_count ≥ 1`, ordered failure times, `version`, partial unique index `uq_incidents_one_unresolved_per_pipeline`) and `incident_runs` (run id as primary key); rollback drops only these tables |
| D52 | API endpoint and validation | In progress | Finish → incident in one transaction; `GET …/incidents` (status/pipeline filters, cursor) and `GET …/incidents/{id}`; runs show `incident_id` ([API README](../../services/api/README.md#incidents)). Acknowledge/resolve not started |
| D53 | UI workflow with error states | Not started | |
| D54 | Unit and integration tests | In progress | `tests/test_incidents.py`: opening, joining, replays, new incident after resolution, filters and pages, invalid cursors, workspace scoping, CHECKs, the partial unique index, rollback |
| D55 | Observability and security checks | In progress | Incident log lines carry incident/run/pipeline ids, number and count only (test checks an error summary never reaches the log); non-members `404`; clients cannot create incidents (`405`) |
| D56 | Demo, regressions and next risks | Not started | |

## Acceptance cases

| ID | Given | When | Then |
|---|---|---|---|
| AC-08.1 | `ingest_raw_sources` with no incident | a run finishes `failed` | `INC-1` is `open`, titled `ingest_raw_sources failed`, `failure_count` 1, first and last run = that run; the run shows `incident_id` |
| AC-08.2 | An open incident | a later run of the same pipeline fails (a successful run in between) | the run joins it: `failure_count` 2, `last_run_id` moves, `version` 2, still `open` |
| AC-08.3 | A failed run | the finish call is replayed | `200`, nothing counted twice |
| AC-08.4 | 12 runs of one pipeline | all finish `failed` at the same moment | one incident with `failure_count` 12 (PostgreSQL) |
| AC-08.5 | The pipeline's incident is resolved | the pipeline fails again | `INC-2` opens; `INC-1` stays resolved with its count |
| AC-08.6 | Incidents in several states | listed with `status`, `pipeline_id`, `limit`/`cursor` | newest number first, filters combine, pages never repeat; unknown status or a forged cursor → `422` |
| AC-08.7 | An incident | its detail is read | counted runs newest business date first, with `error_summary` and the failed tasks |
| AC-08.8 | A non-member, no token, another workspace | they read incidents | `404`, `401`, `404` |
| AC-08.9 | A failure with an `error_summary` containing a secret-looking string | it is recorded | the incident log line has ids and counts only |

## Notes

- Verified with SQLite (API suite) and on embedded PostgreSQL 17: models
  match the migrations, 12 concurrent failed finishes through uvicorn → one
  incident, CHECKs and the partial unique index refuse bad rows, `0011`
  down/up keeps the runs.
- A successful run does not resolve an incident; acknowledging and resolving
  (with the incident `version`) come with the web view.
