# 0003. Incidents are opened by the API from failed runs

- **Status:** Accepted
- **Date:** 2026-12-07

## Context

Week 8 adds a failure incident workflow. Failed runs are already recorded with
a stable ID and an immutable history ([ADR 0002](0002-airflow-run-tracking.md)),
but nobody is asked to look at them. A nightly DAG that breaks fails again
every night; one incident per failed run would bury the inbox, and an
incident that only lives in the web app could be missed by API clients.

Incidents must not depend on the orchestrator doing the right thing: Airflow
retries the finish call, and two runs of one pipeline (a retry and a backfill)
can fail at the same moment.

## Decision

- The API opens incidents itself when `POST …/runs/{run_id}/finish` records
  `failed`, in the same transaction as the status change. There is no client
  endpoint to create one.
- One unresolved incident per pipeline. Later failures **join** it
  (`failure_count`, `last_run_id`, `last_failed_at`, `version` move forward);
  once it is resolved, the next failure opens a new incident.
- `incident_runs` is keyed by run id, so a replayed finish or a race can never
  count a run twice or in two incidents.
- The workspace row is locked while an incident is chosen and numbered
  (`INC-<n>`, per workspace). A partial unique index on `pipeline_id WHERE
  status <> 'resolved'` backs this in the database.
- Statuses are `open` → `acknowledged` → `resolved`; CHECKs tie them to
  `acknowledged_at` and `resolved_at`. Acknowledge/resolve endpoints follow
  with the web view and use the incident `version` for optimistic locking.

## Consequences

- A failure cannot be recorded without its incident, and the incident count
  follows the run history exactly.
- A pipeline that keeps failing while someone is already working on it does
  not reopen or re-alert; its incident just grows.
- A later successful run does not resolve the incident on its own — a person
  decides. The incident view shows the counted failures; showing recovery is
  left for the web view.
- Rolling back `0011` drops incidents; upgrading again does not recreate them
  from past failed runs.
