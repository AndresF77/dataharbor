# Setup guide

Two ways to run DataHarbor locally:

- **Quick start** — API on SQLite with the in-memory object store, worker and
  web app on the host. No Docker. Enough for the [demo](demo.md) and for
  working on the API, worker or web app.
- **Full stack** — PostgreSQL, MinIO, Redis and Airflow from Docker Compose,
  as described in [ADR 0001](adr/0001-local-data-platform-and-fixtures.md).

Everything uses synthetic data from [`packages/fixtures`](../packages/fixtures/README.md).

## Prerequisites

| Tool | Version | Used by |
|---|---|---|
| Python | 3.11 or newer (CI uses 3.12) | API, worker, fixtures, demo script |
| Node.js | 20.19 or newer (CI uses 22) | web app |
| Docker with Compose v2 | any recent | full stack only |

## Quick start (no Docker)

One virtual environment holds the API, the worker (with dbt) and the fixture
generator:

```bash
python3 -m venv .venv
.venv/bin/pip install -e 'services/api[test]' -e 'services/worker[test,dbt]' -e packages/fixtures
. .venv/bin/activate
```

Create the metadata database, seed the demo workspace and start the API:

```bash
export DATAHARBOR_DATABASE_URL=sqlite:///$PWD/dataharbor-local.db
export DATAHARBOR_OBJECT_STORE=memory      # landed files live in the API process
cd services/api
alembic upgrade head
python -m dataharbor_api.seed              # prints one token per role; keep them
uvicorn dataharbor_api.main:create_app --factory --port 8000
```

`python -m dataharbor_api.seed` can be run again: it keeps the data and only
issues new tokens. With `DATAHARBOR_OBJECT_STORE=memory` the landed files are
lost when the API stops, while their records stay in the database, so start
from a new database file after a restart (or use MinIO, below).

Check it: `curl http://127.0.0.1:8000/health/ready` answers
`{"status": "ready", …}` once the schema is at the latest migration. The
OpenAPI docs are at <http://127.0.0.1:8000/v1/docs>.

Web app, in a second terminal:

```bash
cd apps/web
npm ci
npm run dev        # http://localhost:5173, forwards /v1 to DATAHARBOR_API_URL (default http://127.0.0.1:8000)
```

Sign in with the engineer token from the seed. Then run the
[demo](demo.md) to fill the workspace with runs, an incident, a summary and a
backfill.

## Full stack (Docker Compose)

```bash
cp .env.example .env      # change every change-me-… password; on Linux set AIRFLOW_UID=$(id -u)
docker compose --env-file .env -f infra/compose/compose.yaml up -d
```

This starts PostgreSQL (`dataharbor`, `warehouse` and `airflow` databases),
MinIO with the landing bucket, Redis and Airflow; ports and details are in
[infra/compose/README.md](../infra/compose/README.md). Point the API at them
(the values must match `.env`):

```bash
set -a; . ./.env; set +a          # exports DATAHARBOR_DATABASE_URL, DATAHARBOR_MINIO_* …
cd services/api
alembic upgrade head
python -m dataharbor_api.seed
uvicorn dataharbor_api.main:create_app --factory --host 0.0.0.0 --port 8000
```

`--host 0.0.0.0` lets the Airflow containers reach the API. Put the engineer
token and the workspace id in `.env` as `DATAHARBOR_WORKER_TOKEN` and
`DATAHARBOR_WORKER_WORKSPACE_ID`, generate the clean fixture set
(`DATAHARBOR_SOURCE_DIR_HOST` points at it) and restart the Airflow services:

```bash
python -m dataharbor_fixtures generate --out packages/fixtures/out/clean
docker compose --env-file .env -f infra/compose/compose.yaml up -d --force-recreate airflow-webserver airflow-scheduler
```

The DAG `dataharbor_ingest_raw_sources` then reports every run to the API. To
build the warehouse models, load a landed date and run dbt from the host:

```bash
cd services/worker
python -m dataharbor_worker load-raw --business-date 2026-02-23
cd dbt && dbt build --profiles-dir .        # also writes target/manifest.json
```

Import `services/worker/dbt/target/manifest.json` as lineage with
`POST /v1/workspaces/{id}/lineage/imports` (or `scripts/demo.py --dbt-manifest`).

To start again from nothing: `docker compose … down -v` (drops all local data).

## Settings

| Component | Where the settings are listed |
|---|---|
| API | [services/api/README.md](../services/api/README.md) (`DATAHARBOR_DATABASE_URL`, `DATAHARBOR_OBJECT_STORE`, `DATAHARBOR_MINIO_*`, `DATAHARBOR_SUMMARY_MODEL`, `DATAHARBOR_SUMMARY_DAILY_TOKEN_BUDGET`, …) |
| Worker | [services/worker/README.md](../services/worker/README.md#settings) (`DATAHARBOR_API_URL`, `DATAHARBOR_API_TOKEN`, `DATAHARBOR_WORKSPACE_ID`, `DATAHARBOR_SOURCE_DIR`, `DATAHARBOR_WAREHOUSE_*`) |
| Web | [apps/web/README.md](../apps/web/README.md) (`DATAHARBOR_API_URL` for the dev server) |
| Compose | [`.env.example`](../.env.example) |

Tokens and passwords are only read from the environment; none is logged.

## Checks (same as CI)

From the repository root, with the virtual environment active:

| Check | Command |
|---|---|
| Lint | `ruff check .` |
| Types | `mypy` (settings in `mypy.ini`, includes `scripts/`) |
| API tests (SQLite, no services) | `cd services/api && pytest` |
| Worker + dbt tests | `cd services/worker && pytest` (dbt tests need a PostgreSQL warehouse via `DATAHARBOR_TEST_WAREHOUSE_*`, otherwise skipped) |
| Fixture tests | `cd packages/fixtures && python -m pytest` |
| Migrations on PostgreSQL | `alembic upgrade head && alembic downgrade base && alembic upgrade head` against an empty database |
| Web | `cd apps/web && npm run typecheck && npm test && npm run build` |
| Demo | `python scripts/demo.py --token <engineer token>` against a freshly seeded API ([demo.md](demo.md)) |

The workflow is [.github/workflows/ci.yml](../.github/workflows/ci.yml); its
`demo` job runs the walkthrough twice on SQLite and checks that no token
reaches the API log.
