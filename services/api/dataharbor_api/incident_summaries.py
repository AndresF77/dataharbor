"""Run summaries of incidents: `/v1/workspaces/{workspace_id}/incidents/{incident_id}/summaries`.

`POST …/summaries` (engineer) builds the incident's evidence (see
`run_summaries`), asks the configured model for a summary and stores the
checked result as a `draft`:

- The same evidence already summarised by the same model and prompt, as a
  draft or accepted summary → that row again (`200`,
  `Idempotent-Replayed: true`); no tokens are spent.
- No model configured, the model is down or its client raises anything
  (timeout, refused connection, bug) → `503` `model_unavailable`, nothing
  stored; the log carries the exception class only.
- The workspace's tokens for the UTC day would go over
  `summary_daily_token_budget` → `429` `budget_exceeded`, nothing stored.
- A reply that is not strict JSON, has the wrong shape, cites unknown
  evidence or uses numbers its citations don't contain → stored as `failed`
  with reason codes only, `502` `model_output_invalid`.

A summary changes nothing else: it is advice. `POST …/{summary_id}/review`
(engineer) accepts or dismisses a draft; a draft written for an older
incident version (`outdated`) can only be dismissed. Viewers can list and
read summaries. Logs carry ids, codes and token counts, never evidence or
model text.
"""

import logging
import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from dataharbor_api.auth import WorkspaceAccess, get_session, require_role
from dataharbor_api.errors import ApiError
from dataharbor_api.incidents import load_incident, reference
from dataharbor_api.models import (
    Incident,
    IncidentRun,
    IncidentSummaryDraft,
    PipelineRun,
    PipelineRunTask,
    Role,
    SummaryStatus,
    TaskStatus,
)
from dataharbor_api.run_summaries import (
    INSTRUCTIONS,
    MAX_RUNS,
    PROMPT_VERSION,
    Evidence,
    FailedTaskFacts,
    IncidentFacts,
    ModelUnavailable,
    RunFacts,
    SummaryModel,
    SummaryRejected,
    SummaryRequest,
    build_evidence,
    estimate_tokens,
    parse_summary,
)

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/v1/workspaces/{workspace_id}/incidents/{incident_id}/summaries",
    tags=["incident summaries"],
)


class StatementOut(BaseModel):
    text: str
    citations: list[str]


class EvidenceOut(BaseModel):
    id: str
    kind: Literal["incident", "run", "task"]
    text: str
    run_id: uuid.UUID | None
    task_id: str | None


class ModelOut(BaseModel):
    name: str
    version: str


class SummaryOut(BaseModel):
    id: uuid.UUID
    incident_id: uuid.UUID
    incident_reference: str
    status: SummaryStatus
    headline: StatementOut | None
    points: list[StatementOut] | None
    error_codes: list[str] | None
    evidence: list[EvidenceOut]
    evidence_sha256: str
    model: ModelOut
    prompt_version: str
    input_tokens: int
    output_tokens: int
    incident_version: int
    outdated: bool = Field(description="The incident changed after this summary was written")
    created_by_user_id: uuid.UUID | None
    created_at: datetime
    reviewed_by_user_id: uuid.UUID | None
    reviewed_at: datetime | None


class SummaryPage(BaseModel):
    items: list[SummaryOut]
    truncated: bool


class Decision(str, Enum):
    ACCEPT = "accept"
    DISMISS = "dismiss"


class ReviewIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Decision


def incident_facts(session: Session, incident: Incident, pipeline_name: str) -> IncidentFacts:
    """The incident's runs (newest business date first) with their failed tasks."""
    runs = session.scalars(
        select(PipelineRun)
        .join(IncidentRun, IncidentRun.run_id == PipelineRun.id)
        .where(IncidentRun.incident_id == incident.id)
        .order_by(
            PipelineRun.business_date.desc(), PipelineRun.finished_at.desc(), PipelineRun.id
        )
    ).all()
    shown = runs[:MAX_RUNS]
    tasks: dict[uuid.UUID, list[FailedTaskFacts]] = {run.id: [] for run in shown}
    if shown:
        rows = session.scalars(
            select(PipelineRunTask)
            .where(
                PipelineRunTask.run_id.in_(list(tasks)),
                PipelineRunTask.status == TaskStatus.FAILED.value,
            )
            .order_by(PipelineRunTask.recorded_at, PipelineRunTask.task_id)
        ).all()
        for task in rows:
            tasks[task.run_id].append(FailedTaskFacts(task_id=task.task_id, message=task.message))
    facts = [
        RunFacts(
            run_id=str(run.id),
            external_run_id=run.external_run_id,
            trigger=run.trigger,
            business_date=run.business_date,
            finished_at=run.finished_at,
            error_summary=run.error_summary,
            failed_tasks=tuple(tasks[run.id]),
        )
        for run in shown
    ]
    # Runs past MAX_RUNS only count as omitted; their tasks are never loaded.
    facts += [
        RunFacts(str(run.id), "", run.trigger, run.business_date, run.finished_at, None)
        for run in runs[MAX_RUNS:]
    ]
    return IncidentFacts(
        reference=reference(incident.number),
        pipeline_name=pipeline_name,
        status=incident.status,
        failure_count=incident.failure_count,
        first_failed_at=incident.first_failed_at,
        last_failed_at=incident.last_failed_at,
        runs=facts,
    )


def _out(row: IncidentSummaryDraft, incident: Incident) -> SummaryOut:
    return SummaryOut(
        id=row.id,
        incident_id=row.incident_id,
        incident_reference=reference(incident.number),
        status=SummaryStatus(row.status),
        headline=StatementOut.model_validate(row.headline) if row.headline is not None else None,
        points=row.points,
        error_codes=row.error_codes,
        evidence=row.evidence,
        evidence_sha256=row.evidence_sha256,
        model=ModelOut(name=row.model_name, version=row.model_version),
        prompt_version=row.prompt_version,
        input_tokens=row.input_tokens,
        output_tokens=row.output_tokens,
        incident_version=row.incident_version,
        outdated=row.incident_version != incident.version,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
        reviewed_by_user_id=row.reviewed_by_user_id,
        reviewed_at=row.reviewed_at,
    )


def _tokens_used_today(session: Session, workspace_id: uuid.UUID, now: datetime) -> int:
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    used = session.scalar(
        select(
            func.coalesce(
                func.sum(IncidentSummaryDraft.input_tokens + IncidentSummaryDraft.output_tokens), 0
            )
        ).where(
            IncidentSummaryDraft.workspace_id == workspace_id,
            IncidentSummaryDraft.created_at >= day_start,
        )
    )
    return int(used or 0)


def _store(
    session: Session,
    access: WorkspaceAccess,
    incident: Incident,
    model: SummaryModel,
    evidence: Evidence,
    now: datetime,
    **result,
) -> IncidentSummaryDraft:
    row = IncidentSummaryDraft(
        workspace_id=access.workspace.id,
        incident_id=incident.id,
        incident_version=incident.version,
        model_name=model.name,
        model_version=model.version,
        prompt_version=PROMPT_VERSION,
        evidence=evidence.as_json(),
        evidence_sha256=evidence.sha256,
        created_by_user_id=access.user.id,
        created_at=now,
        **result,
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


@router.post("", response_model=SummaryOut, status_code=201)
def create_summary(
    incident_id: uuid.UUID,
    request: Request,
    response: Response,
    access: WorkspaceAccess = Depends(require_role(Role.ENGINEER)),
    session: Session = Depends(get_session),
) -> SummaryOut:
    """Draft a cited run summary of the incident (advice only; nothing else changes)."""
    incident, pipeline_name = load_incident(session, access.workspace.id, incident_id)
    evidence = build_evidence(incident_facts(session, incident, pipeline_name))
    model: SummaryModel | None = request.app.state.summary_model
    if model is None:
        raise ApiError(
            503, "Run summaries are turned off", {"reason": "model_unavailable"}
        )

    existing = session.scalar(
        select(IncidentSummaryDraft)
        .where(
            IncidentSummaryDraft.incident_id == incident.id,
            IncidentSummaryDraft.evidence_sha256 == evidence.sha256,
            IncidentSummaryDraft.model_name == model.name,
            IncidentSummaryDraft.model_version == model.version,
            IncidentSummaryDraft.prompt_version == PROMPT_VERSION,
            IncidentSummaryDraft.status.in_(
                [SummaryStatus.DRAFT.value, SummaryStatus.ACCEPTED.value]
            ),
        )
        .order_by(IncidentSummaryDraft.created_at.desc())
        .limit(1)
    )
    if existing is not None:
        response.status_code = 200
        response.headers["Idempotent-Replayed"] = "true"
        return _out(existing, incident)

    summary_request = SummaryRequest(PROMPT_VERSION, INSTRUCTIONS, evidence)
    now = datetime.now(timezone.utc)
    budget = request.app.state.settings.summary_daily_token_budget
    used = _tokens_used_today(session, access.workspace.id, now)
    if used + estimate_tokens(summary_request.rendered()) > budget:
        logger.info(
            "summary refused budget workspace=%s incident=%s used=%s budget=%s",
            access.workspace.id, incident.id, used, budget,
        )
        raise ApiError(
            429,
            "The workspace's daily token budget for run summaries is spent",
            {"reason": "budget_exceeded", "budget": budget, "used": used},
        )

    try:
        reply = model.summarize(summary_request)
    except Exception as error:  # any adapter failure means "unavailable"
        # Timeouts, refused connections or a broken client all leave nothing stored;
        # only the exception class is logged (its text may quote the evidence).
        logger.warning(
            "summary model unavailable workspace=%s incident=%s model=%s error=%s",
            access.workspace.id, incident.id, model.name,
            "unavailable" if isinstance(error, ModelUnavailable) else type(error).__name__,
        )
        raise ApiError(
            503, "The summary model is unavailable; try again later",
            {"reason": "model_unavailable"},
        ) from None

    tokens = {"input_tokens": max(0, reply.input_tokens),
              "output_tokens": max(0, reply.output_tokens)}
    try:
        output = parse_summary(reply.raw, evidence)
    except SummaryRejected as rejected:
        row = _store(
            session, access, incident, model, evidence, now,
            status=SummaryStatus.FAILED.value, error_codes=rejected.codes, **tokens,
        )
        logger.warning(
            "summary rejected summary=%s incident=%s model=%s codes=%s tokens=%s",
            row.id, incident.id, model.name, ",".join(rejected.codes),
            row.input_tokens + row.output_tokens,
        )
        raise ApiError(
            502,
            "The model's summary did not pass the checks and was not kept as a draft",
            {"reason": "model_output_invalid", "codes": rejected.codes, "summary_id": str(row.id)},
        ) from None

    row = _store(
        session, access, incident, model, evidence, now,
        status=SummaryStatus.DRAFT.value,
        headline=output.headline.model_dump(),
        points=[point.model_dump() for point in output.points],
        **tokens,
    )
    logger.info(
        "summary drafted summary=%s incident=%s model=%s points=%s tokens=%s",
        row.id, incident.id, model.name, len(output.points),
        row.input_tokens + row.output_tokens,
    )
    return _out(row, incident)


@router.get("", response_model=SummaryPage)
def list_summaries(
    incident_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=50),
    access: WorkspaceAccess = Depends(require_role(Role.VIEWER)),
    session: Session = Depends(get_session),
) -> SummaryPage:
    """The incident's summaries, newest first (failed ones included)."""
    incident, _ = load_incident(session, access.workspace.id, incident_id)
    rows = session.scalars(
        select(IncidentSummaryDraft)
        .where(IncidentSummaryDraft.incident_id == incident.id)
        .order_by(IncidentSummaryDraft.created_at.desc(), IncidentSummaryDraft.id)
        .limit(limit + 1)
    ).all()
    return SummaryPage(
        items=[_out(row, incident) for row in rows[:limit]], truncated=len(rows) > limit
    )


def _load(
    session: Session, incident: Incident, summary_id: uuid.UUID, *, lock: bool = False
) -> IncidentSummaryDraft:
    query = select(IncidentSummaryDraft).where(
        IncidentSummaryDraft.id == summary_id, IncidentSummaryDraft.incident_id == incident.id
    )
    row = session.scalar(query.with_for_update() if lock else query)
    if row is None:
        raise HTTPException(404, "Summary not found")
    return row


@router.get("/{summary_id}", response_model=SummaryOut)
def get_summary(
    incident_id: uuid.UUID,
    summary_id: uuid.UUID,
    access: WorkspaceAccess = Depends(require_role(Role.VIEWER)),
    session: Session = Depends(get_session),
) -> SummaryOut:
    incident, _ = load_incident(session, access.workspace.id, incident_id)
    return _out(_load(session, incident, summary_id), incident)


@router.post("/{summary_id}/review", response_model=SummaryOut)
def review_summary(
    incident_id: uuid.UUID,
    summary_id: uuid.UUID,
    body: ReviewIn,
    access: WorkspaceAccess = Depends(require_role(Role.ENGINEER)),
    session: Session = Depends(get_session),
) -> SummaryOut:
    """Accept or dismiss a draft. Only drafts can be reviewed; outdated ones only dismissed."""
    incident, _ = load_incident(session, access.workspace.id, incident_id)
    row = _load(session, incident, summary_id, lock=True)
    if row.status != SummaryStatus.DRAFT.value:
        raise ApiError(
            409, f"This summary is {row.status}, not a draft",
            {"reason": "summary_not_draft", "status": row.status},
        )
    if body.decision is Decision.ACCEPT and row.incident_version != incident.version:
        raise ApiError(
            409,
            "The incident changed after this summary was written; draft a new one",
            {"reason": "summary_outdated", "incident_version": incident.version},
        )
    row.status = (
        SummaryStatus.ACCEPTED if body.decision is Decision.ACCEPT else SummaryStatus.DISMISSED
    ).value
    row.reviewed_at = datetime.now(timezone.utc)
    row.reviewed_by_user_id = access.user.id
    session.commit()
    session.refresh(row)
    logger.info(
        "summary %s summary=%s incident=%s user=%s",
        row.status, row.id, incident.id, access.user.id,
    )
    return _out(row, incident)

