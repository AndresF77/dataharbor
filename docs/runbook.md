# Runbook

What to do when something goes wrong in a local or demo deployment. Every
API error has the envelope `{"error": {"code", "message", "request_id",
"details"}}` and every response an `X-Request-ID` header; search the API log
for that id. Logs carry ids, counts, statuses and reason codes only — never
tokens, file contents, error texts or summary text — so they can be shared.

## Health

| Check | Healthy | If not |
|---|---|---|
| `GET /health` | `200` | The API process is down: restart `uvicorn` |
| `GET /health/ready` | `200` `ready` | `503` with the failing check: `database` → the database is unreachable (check `DATAHARBOR_DATABASE_URL`, `docker compose ps`); `migrations` → `schema_revision` ≠ `expected_revision`, run `alembic upgrade head` |
| `docker compose --env-file .env -f infra/compose/compose.yaml ps` | every service `healthy`, `minio-init`/`airflow-init` exited 0 | Read the service log (`… logs <service>`); a changed PostgreSQL password needs a volume reset or `ALTER ROLE` (see infra/compose/README.md) |

## Failed pipeline run → incident

A failed run opens (or joins) the pipeline's incident `INC-n`.

1. Open the incident (web **Incidents**, or `GET …/incidents/{id}`) and
   **Acknowledge** it so others know it is being handled. Later failures of
   the same pipeline join it.
2. Read the failed tasks. The `land_*` task message says why:

   | Message | Cause | Fix |
   |---|---|---|
   | `rejected by contract vN: … (missing_column, unexpected_column, …)` | The source file doesn't match the dataset's ingestion contract | Get a corrected file, or publish a new contract version if the change is intended (`POST …/contract` with `based_on_version`); check a sample with `POST …/contract/validate` first |
   | `listed in the manifest but missing`, `No manifest.json …`, `Manifest lists N … files` | The source directory or its `manifest.json` is incomplete or wrong | Re-deliver the file set with a correct manifest |
   | `Dataset … is not registered` | The workspace lacks the raw dataset | Register it, or re-run the seed for the demo workspace |

3. Optionally draft a summary (`POST …/incidents/{id}/summaries`). It is
   advice: check its citations against the evidence and accept or dismiss it.
   It never changes runs or incidents.
4. Once the source is fixed, backfill the failed dates (next section).
5. **Mark resolved** with the version on screen. A `409` `stale_version`
   means someone changed it or a new failure joined — reload and decide again.

## Backfill a fixed date range

1. Preview: `POST …/backfills/preview` with the pipeline, the inclusive date
   range (≤ 92 dates, none in the future) and a reason. Send an
   `Idempotency-Key` so a retried request returns the same `BF-n`.
2. Review `plan` (`run` / `skip` / `blocked` per date), `affected_datasets`
   and `warnings`. `blocked` means a run is still in progress — wait for it.
   Already succeeded dates are skipped unless `rerun_succeeded` is true.
3. Start with the reviewed `plan_sha256`. `409` `plan_changed` lists
   `changed_dates`: runs moved since the preview, so preview again. `409`
   `stale_preview` means the digest isn't this preview's.
4. Run it: `python -m dataharbor_worker backfill --backfill-id <id>` with the
   corrected source directory. If it stops halfway (crash, API outage), run
   the same command again: finished dates report `already_finished` and
   nothing lands twice.
5. Check `GET …/backfills/{id}` → `progress`. Failed backfill runs join the
   pipeline's incident like any failed run.

## Common API answers

| Answer | Meaning | Action |
|---|---|---|
| `401` | Missing, malformed or unknown token | Use a current token; `python -m dataharbor_api.seed` issues new demo tokens |
| `403` | The role isn't enough (viewers read only) | Use an engineer or admin |
| `404` on a workspace resource | Not a member, or the id belongs to another workspace | Check the workspace id |
| `409` `stale_version` | Someone changed the record since it was read | Reload, then repeat the change if it still applies |
| `413` on landing | File larger than `DATAHARBOR_MAX_LANDING_BYTES` | Split the file or raise the limit |
| `503` on landing / verify | MinIO unreachable; nothing was recorded | Check MinIO (`docker compose ps`), then retry — the same bytes are recognised as a duplicate |
| `503` `model_unavailable` on summaries | `DATAHARBOR_SUMMARY_MODEL=off`, or the model failed; nothing stored | Retry later; the log names the exception class only |
| `502` `model_output_invalid` | The model's reply failed the citation checks; stored as `failed` with reason codes | Draft again; if it repeats, check the prompt/model version |
| `429` `budget_exceeded` | The workspace's summary token budget for the UTC day is used up | Wait for the next UTC day or raise `DATAHARBOR_SUMMARY_DAILY_TOKEN_BUDGET` |

## Landed files and integrity

`POST …/datasets/{id}/files/{file_id}/verify` re-reads the stored object and
compares its SHA-256 with the record. A mismatch means the object changed in
storage: re-land the original file and investigate the bucket. Quality checks
verify the checksum before they read a file.

## Migrations and rollback

- Apply with `alembic upgrade head`; each migration's docstring states what a
  rollback loses (listed in services/api/README.md).
- `0013` refuses to roll back once a backfill has been started, so run
  history isn't left without its backfill links. Restore a database backup
  instead of downgrading past it.
- After a rollback, `/health/ready` reports `migrations` until the schema is
  back at head.

## Secrets

- Tokens are stored as hashes; a lost token can't be recovered — issue a new
  one (the seed does this for demo users). Earlier tokens stay valid: there
  is no revocation endpoint yet, so revoke a leaked token by setting
  `revoked_at` on its `api_tokens` row (rows are found by `user_id` and
  `label`; the token itself is never stored).
- Never put real data or credentials into fixture files, task messages or
  incident notes. Summaries redact secrets and email addresses from run and
  task texts before the model sees them, but stored run records keep the
  original text.
