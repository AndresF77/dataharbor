# Week 11 progress — Scale, recovery and security tests

| Day | Task | Status | Evidence |
|---|---|---|---|
| D71 | Acceptance cases and ADR | Done | Acceptance cases below; no new decision, so no ADR (the tests check ADR 0003–0005) |
| D72 | Core data schema and migration | Not needed | No schema change |
| D73 | API endpoint and validation | Done | One fix: any exception from the summary model client is a `503` `model_unavailable` (it was an unhandled `500` unless the adapter raised `ModelUnavailable`) |
| D74 | UI workflow with error states | Not started | — |
| D75 | Unit and integration tests | Done | `services/api/tests/test_scale.py`, `test_recovery.py`, `test_security.py` |
| D76 | Observability and security checks | Done | Secrets and injected text checked in the model prompt, stored summaries and logs; model failures log the exception class only |
| D77 | Demo, regressions and next risks | In progress | See notes |

## Acceptance cases

| ID | Given | When | Then |
|---|---|---|---|
| AC-11.1 | An incident with 26 failed runs, the newest with 15 failed tasks | a summary is drafted | evidence holds 20 runs and 10 tasks of the newest run; 6 runs and 5 tasks counted as omitted; the prompt stays under 40,000 characters |
| AC-11.2 | One failed run, then 29 more with 3 failed tasks each | the incident detail is read and a summary drafted | both send the same number of SQL statements as with one run |
| AC-11.3 | 30 incidents | they are paged 7 at a time | 5 pages, every incident once, newest first; `limit=201` → `422` |
| AC-11.4 | 52 stored summaries | they are listed | 20 by default, 50 at most with `truncated: true`; `limit=51` → `422` |
| AC-11.5 | A draft, an accepted review, a backfill preview with an `Idempotency-Key`, a finished run | the API process restarts | the draft is reused, the review stays final, the preview key replays the same backfill, a replayed finish counts once, a stale incident version is still `409` |
| AC-11.6 | The model times out, refuses connections or its client crashes | a summary is drafted | `503` `model_unavailable`, nothing stored, the error text not logged; once the model is back the next call drafts one summary |
| AC-11.7 | Run and task texts holding a URL password, bearer token, API key, AWS key, DataHarbor token and an email | a summary is drafted | none of them reaches the model prompt, the response or the logs |
| AC-11.8 | A task message with line breaks, a fake `[E99]` item, bidi and zero-width characters | a summary is drafted | the prompt still has exactly E1–E3, one per line, with the fake item inside E2's text and no invisible characters |
| AC-11.9 | A model that repeats injected numbers, adds fields or wraps JSON in Markdown | a summary is drafted | `502`, stored as `failed` without text |
| AC-11.10 | An engineer of two workspaces, two incidents in one workspace | they use an incident or summary id under the wrong workspace or incident | `404`; nothing changes |
| AC-11.11 | Missing, malformed or unknown bearer tokens | summary routes are called | `401` with `WWW-Authenticate: Bearer`; a rejected review body is not echoed |

## Notes

- Run on SQLite with the API suite. Query counts are compared, not fixed,
  so they hold for PostgreSQL too.
- Next risks: the scale tests use tens of rows, not production volumes;
  budget and reuse are still not serialised (ADR 0005); no web screens for
  summaries or backfills.
