# DataHarbor

**Data reliability for small analytics teams.** DataHarbor gives one place to see pipeline runs, dataset lineage, freshness and failed quality checks, and shows which downstream datasets a broken upstream source affects.

> **Status:** early development, following a 6-week roadmap (see below). The project uses only synthetic data and local services.

## The problem

Small analytics teams run scheduled transformations, but when something breaks they have to piece together:

- which run failed and why
- whether a dataset is stale or failed a quality check
- which downstream tables and reports are affected
- how to safely re-run, or backfill, the missing data

DataHarbor answers these questions with lineage, quality rules and a safe backfill workflow.

## Who it's for

- **Data engineers:** run and troubleshoot ingestion and orchestration
- **Analytics engineers:** build and test dbt models
- **Data consumers:** check whether the data they rely on is fresh and trustworthy
- **Platform admins:** manage workspaces, permissions and operations

## Demo workflow

1. Load sample orders and payments data
2. Schedule ingestion
3. Transform staging tables with dbt
4. Trigger a failing schema or quality check
5. Trace the affected downstream datasets
6. Review a proposed fix
7. Replay a backfill safely

## Planned features

- Dataset and pipeline registry
- Synthetic CSV/JSON source connectors
- Airflow orchestration and run history
- dbt model builds and test results
- Column-level metadata and dataset lineage
- Freshness and data-quality rule engine
- Incident and alert inbox
- Backfill preview and approval
- AI-assisted run summaries that cite the actual logs
- Runbooks and an operational dashboard

## Tech stack

| Layer | Technology |
|---|---|
| Frontend | React, TypeScript |
| API | Python, FastAPI |
| Orchestration | Apache Airflow |
| Transformations | dbt Core |
| Database | PostgreSQL |
| Object storage | MinIO |
| Cache | Redis |
| Local environment | Docker Compose |
| CI | GitHub Actions |

## Architecture

The API is the authoritative record of datasets, runs and incidents. Airflow orchestrates ingestion and dbt builds; results, lineage and quality outcomes flow back into PostgreSQL. Raw files land in MinIO.

```mermaid
flowchart LR
  User[Data team] --> Web[React app]
  Web --> API[FastAPI service]
  API --> DB[(PostgreSQL)]
  Airflow[Apache Airflow] --> Landing[(MinIO landing zone)]
  Airflow --> DBT[dbt Core]
  DBT --> DB
  Airflow --> API
  API --> AI[Optional AI adapter]
```

### Planned repository layout

```text
dataharbor/
├── apps/web/              # React frontend
├── services/api/          # FastAPI service
├── services/worker/       # Airflow DAGs, task logic and dbt project
├── packages/fixtures/     # synthetic source data
├── infra/compose/         # local services
├── tests/                 # integration and end-to-end tests
└── docs/                  # architecture decisions and progress notes
```

## Design rules

- Re-running ingestion or a backfill never duplicates data.
- Backfills are previewed and approved before they run.
- Lineage and quality results come from real run metadata, not guesses.
- AI summaries must cite real log lines and never take action on their own.
- Permissions are enforced on the server for every workspace.

## Roadmap

| Week | Focus | Status |
|---|---|---|
| Week 1 | **Foundation** — Add Compose stack for PostgreSQL, MinIO, Airflow and Redis, add deterministic synthetic source data generator with tests | ✅ Done |
| Week 2 | **Registry & ingestion** — Bootstrap FastAPI service with health endpoint and migrations, add workspaces, members and role checks, add dataset registry endpoints, define ingestion contracts with schema validation, land source files in MinIO with checksums | ✅ Done |
| Week 3 | **Pipelines** — Add ingestion DAG with run tracking, expose pipeline run history API, add staging and mart models | ✅ Done |
| Week 4 | **Quality & lineage** — Add freshness rules, add data quality check engine and results, build lineage graph from dbt manifest, bootstrap React app with dataset list, add lineage and quality views | ✅ Done |
| Week 5 | **Incidents & backfills** — Open incidents from failed runs, add incident view with acknowledgment, add backfill preview, run idempotent backfills with tests | ✅ Done |
| Week 6 | **AI summaries & release** — Add run summary adapter with mock model and source citations, add scale, recovery and security tests, add lint, typecheck and test workflow, add setup guide, demo script and runbook | Planned |

## Documentation

- [Setup guide](docs/setup.md) — quick start without Docker, full Compose stack, checks
- [Demo script](docs/demo.md) — `scripts/demo.py` walks the demo workflow and checks each step
- [Runbook](docs/runbook.md) — failed runs, incidents, backfills, common API errors
- [Architecture decisions](docs/adr/)
- [Week 1 acceptance cases](docs/acceptance/week-01-local-platform-and-fixtures.md)
- [Progress notes](docs/progress/)
- [Synthetic source data](packages/fixtures/README.md)

## Getting started

The [setup guide](docs/setup.md) has both paths: a quick start that needs only
Python and Node (API on SQLite, files kept in memory), and the full Compose stack.
After seeding, `python scripts/demo.py --token <engineer token>` runs the
[demo](docs/demo.md) end to end.

The local services (PostgreSQL, MinIO, Redis, Airflow) run with Docker Compose; see
[infra/compose/README.md](infra/compose/README.md). Sample source data comes from the
fixture generator (Python 3.11+, no dependencies):

```bash
cd packages/fixtures
python3 -m dataharbor_fixtures generate --out out/clean
python3 -m unittest discover -s tests -t .
```

Application services:

- [API](services/api/README.md) — FastAPI metadata service (workspaces, datasets,
  contracts, landing, runs, freshness, quality, lineage)
- [Worker](services/worker/README.md) — Airflow DAGs and the dbt project
- [Web](apps/web/README.md) — React app: sign-in, workspaces and the dataset list
