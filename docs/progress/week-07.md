# Week 07 progress — dataset lineage graph

| Day | Task | Status | Evidence |
|---|---|---|---|
| D43 | Acceptance cases and ADR | In progress | Acceptance cases below; lineage is read from the dbt manifest the worker's dbt project already produces, so edges are only dependencies dbt declares |
| D44 | Core data schema and migration | In progress | Alembic `0010` `lineage_imports` (per-workspace `sequence` unique, manifest SHA-256, dbt/schema version, relations with their matched dataset, counts CHECK) and `lineage_edges` (unique per import + dataset pair, no self-edges, dataset delete cascades); rollback drops only these tables |
| D45 | API endpoint and validation | In progress | `POST/GET …/lineage/imports`, `GET …/lineage`, `GET …/datasets/{id}/lineage` ([API README](../../services/api/README.md#lineage)) |
| D46 | UI workflow with error states | Done | `apps/web` dataset page `/workspaces/:id/datasets/:datasetId`: upstream/downstream datasets by distance with links, steps to follow (1–10) in the URL, "more lie beyond" note, no-manifest and not-in-manifest states; quality rules in plain words and the 50 newest results (status filter in the URL, failing share, sample record numbers, deleted rules marked); each section loads and retries on its own |
| D47 | Unit and integration tests | In progress | `tests/test_lineage.py`: manifest parsing (sources, seeds, snapshots, `meta` overrides, ignored tests/macros, unsupported schemas, missing nodes, cycles, name clashes, limits), import/replay/re-match, graph replacement, distances and depth truncation, roles and workspace scoping, migration rollback |
| D48 | Observability and security checks | In progress | Imports log ids, SHA-256 and counts only; manifest text (descriptions, SQL) is never echoed or stored beyond relation ids and names; non-members get `404`, viewers cannot import |
| D49 | Demo, regressions and next risks | Not started | |

## Acceptance cases

| ID | Given | When | Then |
|---|---|---|---|
| AC-07.1 | The demo workspace and the manifest of `services/worker/dbt` | it is imported | six relations match the six demo datasets and five edges are stored: `raw_orders → stg_orders`, `raw_payments → stg_payments`, `stg_orders → stg_payments`, `stg_orders → daily_revenue`, `stg_payments → daily_revenue` |
| AC-07.2 | A manifest with a model that has no registered dataset | it is imported | the model is listed in `unmatched` and none of its edges are stored; once the dataset is registered, re-importing the same manifest adds them |
| AC-07.3 | The current import | the same manifest is imported again (also eight times at once) | one import exists; repeats return it with `replayed: true` (`200`) |
| AC-07.4 | A newer manifest without a dependency | it is imported | the graph no longer has that edge; the history lists both imports, newest first |
| AC-07.5 | `daily_revenue` | upstream lineage is read with depth 3 / depth 1 | `stg_orders`, `stg_payments` at distance 1 and `raw_orders`, `raw_payments` at 2 / only distance 1 with `truncated: true` |
| AC-07.6 | A manifest that is not JSON, has schema v9 or v13, depends on a missing node, contains a cycle or maps two relations to one dataset name | it is imported | `422` naming the problem, nothing stored |
| AC-07.7 | A viewer, a non-member, no token | they import or read lineage | viewer reads but gets `403` on import; non-member `404`; no token `401` |
| AC-07.8 | No import yet | lineage is read | an empty graph, `current_import: null` |
| AC-07.9 | The demo manifest imported and a `raw_orders` file with two negative amounts checked | a viewer opens `raw_orders` in the web app | `stg_orders` is listed downstream (direct) and `daily_revenue` two steps away; `amount_non_negative` shows "Failed · error", "2 of N records" and the record numbers |
| AC-07.10 | The dataset page | the lineage API fails | the lineage section shows the error with its request id and "Try again"; facts and quality sections still load |

## Notes

- Verified with SQLite (API suite) and on PostgreSQL 17: `0010` down/up,
  models match the migrations, the real dbt 1.9.1 manifest imported eight
  times concurrently → one `201` and seven replays, the self-edge CHECK,
  deleting a dataset removes its edges. Not run in the Compose stack (no
  Docker on the build machine).
- The Airflow DAG does not import the manifest after dbt runs yet; today it
  is posted by hand (see the API README).
- Web views were checked in Chromium against the API on SQLite with the
  demo seed, the real dbt manifest and one checked `raw_orders` file
  (15 checks, incl. lineage links, URL filters surviving a reload and a
  390 px viewport).
- Lineage is dataset-level. Column-level lineage needs dbt's catalog and is
  still open.
