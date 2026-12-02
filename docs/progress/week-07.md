# Week 07 progress — dataset lineage graph

| Day | Task | Status | Evidence |
|---|---|---|---|
| D43 | Acceptance cases and ADR | In progress | Acceptance cases below; lineage is read from the dbt manifest the worker's dbt project already produces, so edges are only dependencies dbt declares |
| D44 | Core data schema and migration | In progress | Alembic `0010` `lineage_imports` (per-workspace `sequence` unique, manifest SHA-256, dbt/schema version, relations with their matched dataset, counts CHECK) and `lineage_edges` (unique per import + dataset pair, no self-edges, dataset delete cascades); rollback drops only these tables |
| D45 | API endpoint and validation | In progress | `POST/GET …/lineage/imports`, `GET …/lineage`, `GET …/datasets/{id}/lineage` ([API README](../../services/api/README.md#lineage)) |
| D46 | UI workflow with error states | In progress | `apps/web` bootstrapped: token sign-in, workspaces, dataset list with layer filter, paging and loading/empty/error/expired-session states. Lineage view not started |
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

## Notes

- Verified with SQLite (API suite) and on PostgreSQL 17: `0010` down/up,
  models match the migrations, the real dbt 1.9.1 manifest imported eight
  times concurrently → one `201` and seven replays, the self-edge CHECK,
  deleting a dataset removes its edges. Not run in the Compose stack (no
  Docker on the build machine).
- The Airflow DAG does not import the manifest after dbt runs yet; today it
  is posted by hand (see the API README).
- Lineage is dataset-level. Column-level lineage needs dbt's catalog and is
  still open.
