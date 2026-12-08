# Week 10 progress — AI run summaries and source citation validation

| Day | Task | Status | Evidence |
|---|---|---|---|
| D64 | Acceptance cases and ADR | Done | Acceptance cases below; [ADR 0005](../adr/0005-cited-run-summaries.md) |
| D65 | Core data schema and migration | Done | Alembic `0014` `incident_summaries` (status CHECK tied to headline/points/error codes and `reviewed_at`, digest length, non-negative tokens); rollback drops only this table |
| D66 | API endpoint and validation | Done | `POST/GET …/incidents/{id}/summaries`, `GET …/summaries/{summary_id}`, `POST …/summaries/{summary_id}/review` ([API README](../../services/api/README.md#run-summaries)) |
| D67 | UI workflow with error states | Not started | API only so far |
| D68 | Unit and integration tests | Done | `tests/test_run_summaries.py` (evidence, redaction, mock model, refused replies) + `tests/test_incident_summaries.py` (drafts, reuse, outdated drafts, review, failed/unavailable model, budget, roles, CHECKs, `0014` down/up) |
| D69 | Observability and security checks | Done | Log lines carry ids, reason codes and token counts only; evidence is redacted before storage; viewers `403`, non-members `404` |
| D70 | Demo, regressions and next risks | In progress | Checked on embedded PostgreSQL 17; see notes |

## Acceptance cases

| ID | Given | When | Then |
|---|---|---|---|
| AC-10.1 | `INC-1` with two failed runs of `land_raw_payments` | an engineer drafts a summary | `201` `draft`; evidence E1–E5 (incident, run, task, run, task); one point citing E3 and E5 with both business dates; model `mock-summarizer` 1, prompt `run-summary.v1` |
| AC-10.2 | A task message and error summary holding a password and a database URL with credentials | the summary is drafted | stored evidence shows `[redacted]`, never the secret |
| AC-10.3 | A draft exists | a summary is asked for again with no new failure | `200`, `Idempotent-Replayed: true`, same summary, no model call |
| AC-10.4 | A new failure joined the incident | the old draft is accepted | `409` `summary_outdated`; it can be dismissed; a new draft has new evidence |
| AC-10.5 | A model reply that is prose, has no points, cites `E42` or uses a number not in its citations | a summary is drafted | `502` `model_output_invalid` with codes (`invalid_json`, `invalid_shape`, `unknown_citation`, `uncited_number`); stored as `failed` without text |
| AC-10.6 | The model is down or summaries are `off` | a summary is drafted | `503` `model_unavailable`, nothing stored |
| AC-10.7 | The workspace spent its daily token budget | a summary is drafted | `429` `budget_exceeded` with `used`/`budget`; the model is not called |
| AC-10.8 | A viewer, no token, a non-member | they draft, review or read | `403`, `401`, `404`; viewers can list and read |

## Notes

- Verified with SQLite (API suite) and on embedded PostgreSQL 17 through
  uvicorn: models match the migrations, draft/reuse/review, redaction,
  CHECKs refuse inconsistent rows, `0014` down/up.
- Next risks: no web screen yet; budget and reuse are not serialised (see
  ADR 0005); only the mock model exists.
