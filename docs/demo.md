# Demo script

The demo follows the workflow in the README: load sample orders and payments,
ingest them, trace the affected downstream datasets after a schema failure,
review a proposed fix and replay a backfill safely. `scripts/demo.py` drives
it through the API and the worker CLI and checks each outcome, so the same
walkthrough runs in CI (job `demo`) and on a laptop.

## Run it

Start a freshly seeded API as in the [setup guide](setup.md#quick-start-no-docker),
then, from the repository root with the same virtual environment:

```bash
cd services/worker/dbt && DATAHARBOR_WAREHOUSE_USER=unused DATAHARBOR_WAREHOUSE_PASSWORD=unused \
  dbt parse --profiles-dir . && cd ../../..          # writes target/manifest.json; no database needed

export DATAHARBOR_API_TOKEN=<engineer token printed by python -m dataharbor_api.seed>
python scripts/demo.py --dbt-manifest services/worker/dbt/target/manifest.json
```

| Option | Default | Meaning |
|---|---|---|
| `--api-url` | `DATAHARBOR_API_URL` or `http://127.0.0.1:8000` | API base URL |
| `--token` | `DATAHARBOR_API_TOKEN` | An engineer's or admin's token; a viewer's is refused before anything changes |
| `--workspace` | `acme-analytics` | Workspace slug (the seed's demo workspace) |
| `--work-dir` | a new temporary directory | Where the clean and defect fixture sets are generated (reused if present) |
| `--dbt-manifest` | — | dbt `manifest.json` to import as the current lineage; without it step 4 shows whatever lineage was imported before |

Exit code 0 when every check held, 1 otherwise (or when the API is not
reachable), 2 on a usage error. The script never prints tokens.

## What happens

| Step | What the script does | What to look at |
|---|---|---|
| 1. Generate sources | `python -m dataharbor_fixtures generate` twice: a clean set and a set with defects (seed 1042, business dates 2026-02-23 … 2026-03-01). In the defect set the orders file of 2026-02-27 has `amount` renamed to `order_amount` | `manifest.json` in each set lists files, checksums and the injected defects |
| 2. Ingest a clean date | `python -m dataharbor_worker ingest --business-date 2026-02-23` against the clean set, then `POST …/files/{id}/quality-checks` on the landed orders and payments files | Web: dataset pages of `raw_orders` / `raw_payments` show the passed quality results; the run is in the pipeline's run history |
| 3. Ingest the broken date | The same command for 2026-02-27 against the defect set. The orders contract refuses the file (`missing_column`, `unexpected_column`), the task and the run fail, and the run opens incident `INC-n` | Web: **Incidents** → `INC-n`, its failed run and the `land_raw_orders` task message |
| 4. Trace impact | Imports the dbt manifest (`POST …/lineage/imports`) and asks for everything downstream of `raw_orders` | Web: `raw_orders` dataset page, lineage section: `stg_orders` at distance 1, `daily_revenue` and `stg_payments` at distance 2 |
| 5. Summarise | `POST …/incidents/{id}/summaries` drafts a summary with the deterministic mock model; every statement cites evidence ids (`E1` the incident, `E3` the failed task); the engineer accepts it | API: `GET …/incidents/{id}/summaries` (no web screen yet) |
| 6. Backfill the fix | Previews a backfill of 2026-02-27 (`run`, reason `last_run_failed`, affected datasets from the run's task reports plus lineage), starts it with the reviewed `plan_sha256`, runs `python -m dataharbor_worker backfill` against the clean set, then runs it again | The second worker run reports `already_finished`; the orders file of that date is stored exactly once. API: `GET …/backfills/{id}` (no web screen yet) |
| 7. Resolve | `POST …/incidents/{id}/resolve` with the version just read | Web: the incident shows **Resolved** with who and when |

Output of a first run on a fresh database (run ids shortened):

```text
2. Ingest 2026-02-23 (clean) and run the quality rules
  run 0fc7e7bd…: succeeded
  raw_orders orders_2026-02-23.csv: quality passed (pass 3)
  raw_payments payments_2026-02-23.jsonl: quality passed (pass 3)
3. Ingest 2026-02-27 (orders file with a renamed column)
  task land_raw_orders failed: orders_2026-02-27.csv rejected by contract v1: 2 violation(s) (missing_column, unexpected_column)
  run 388ab24e…: failed — 1 task(s) failed: land_raw_orders
  INC-1 open: ingest_raw_sources failed (1 failed run(s))
4. Trace what raw_orders feeds
  imported dbt manifest: 6 datasets matched, 5 edges
  distance 1: stg_orders (staging)
  distance 2: daily_revenue (mart)
  distance 2: stg_payments (staging)
5. Draft a cited summary of INC-1
  INC-1: pipeline ingest_raw_sources keeps failing; the points show where. [E1]
  Task land_raw_orders failed on business dates 2026-02-27. [E3]
6. Backfill 2026-02-27 with the corrected files
  BF-1 2026-02-27: run (last_run_failed)
  affected datasets: raw_customers@0, raw_orders@0, raw_payments@0, stg_orders@1, stg_payments@1, daily_revenue@2
  2026-02-27: succeeded (ran)
  again: 2026-02-27: succeeded (already_finished)
7. Resolve the incident
  INC-1: resolved

16/16 checks passed
```

Running it again on the same database works too: new runs are added, the
broken date opens `INC-2` (the first incident is resolved), the backfill is
`BF-2`, and files that already landed are recognised as duplicates.

## Limits

- The demo lands files through the worker CLI, not an Airflow schedule; with
  the [full stack](setup.md#full-stack-docker-compose) the DAG does the same
  calls.
- Steps 2–6 don't load the warehouse or run dbt models; `load-raw` and
  `dbt build` need the warehouse PostgreSQL (see the worker README).
- Summaries and backfills have no web screens yet; read them through the API
  or `/v1/docs`.
- The mock summary model is deterministic and offline; no hosted model is
  wired in.
