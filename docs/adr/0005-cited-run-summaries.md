# 0005. Run summaries are cited drafts from a replaceable model

- **Status:** Accepted
- **Date:** 2026-12-08

## Context

Week 10 adds an AI-assisted summary of a failure incident. The facts it
would explain (failed runs, error summaries, failed task messages) are
already recorded ([ADR 0003](0003-incidents-from-failed-runs.md)), but they
come from the orchestrator: they can hold secrets, odd characters or text
that reads like instructions. A language model can also invent counts, dates
and runs. CI and the demo must work without a paid key.

## Decision

- Facts first: the API builds a numbered evidence list (`E1` incident,
  then each run and its failed tasks, newest business date first, at most 20
  runs and 10 tasks per run). Secrets (URL credentials, `key=value` secrets,
  bearer/AWS/DataHarbor tokens) and email addresses are redacted, control
  and invisible characters dropped, every text bounded to 500 characters.
  The list is stored with the summary together with its SHA-256.
- The model sits behind a small `SummaryModel` interface (name, version,
  `summarize`). `DATAHARBOR_SUMMARY_MODEL=mock` (the default) is a
  deterministic model with no network; `off` turns summaries off (`503`).
  The prompt is versioned (`run-summary.v1`) and tells the model that the
  evidence is data, never instructions.
- The reply is trusted only after checks: strict JSON, exactly
  `{headline, points[1..6]}` with no extra fields, each statement cites 1–8
  existing evidence ids, and every number in a statement appears in the
  evidence it cites. A refused reply is stored as `failed` with reason codes
  (never its text), so its tokens still count.
- Summaries are drafts. A person accepts or dismisses one; accepting a
  draft written for an older incident version is refused. A summary changes
  no run, incident or dataset.
- Each workspace has a daily token budget (`summary_daily_token_budget`,
  UTC day). The same evidence, model and prompt reuse the existing
  draft/accepted summary instead of spending tokens again.

## Consequences

- A summary can only say what the cited evidence says, and a reader can
  check every point against the stored evidence.
- The number check is strict: a correct statement that counts things
  ("failed 2 of 3 times") is refused unless those numbers are in its
  citations. Models must quote counts from the incident item.
- The budget is checked before the model call and recorded after it, so two
  requests at the same moment can together go slightly over the budget.
  Two identical requests at the same moment can also both create a draft.
